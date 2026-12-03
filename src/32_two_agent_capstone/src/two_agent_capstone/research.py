"""只读研究服务与 JSON 契约，Coordinator 可通过同一接口接入其他实现。"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit
from uuid import uuid4

from .cases import Case

CAPABILITY = "research.evidence.v1"


class WorkflowError(ValueError):
    """任务、交接或审批无法继续时抛出，调用方可将原因显示给用户。"""


class InvalidCompletion(WorkflowError):
    """模型输出无效时携带服务端已报告的费用。"""

    def __init__(self, cost: float | None) -> None:
        super().__init__("模型须返回有效的 JSON 对象。")
        self.cost = cost


class ResearchEndpoint(Protocol):
    """接受任务 JSON，返回带任务 ID 和研究产物的 JSON。"""

    def request(self, task_json: str) -> str: ...


class Backend(Protocol):
    """执行一个角色阶段，返回结构化输出和本次美元成本估计。"""

    def complete(
        self, stage: str, *, goal: str, evidence: list[dict[str, str]], report: dict | None = None,
    ) -> tuple[dict, float | None]: ...


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def validate_report(report: object) -> dict:
    """检查研究状态、来源和事实间的引用关系，拒绝越出契约的字段。"""
    if not isinstance(report, dict) or report.keys() != {"status", "facts", "sources", "uncertainties"}:
        raise WorkflowError("研究产物字段不符合契约。")
    facts, sources, uncertainties = (report[key] for key in ("facts", "sources", "uncertainties"))
    if not all(isinstance(part, list) for part in (facts, sources, uncertainties)):
        raise WorkflowError("事实、来源与不确定性必须是数组。")
    if report["status"] not in ("success", "insufficient_evidence") or bool(facts) != (report["status"] == "success"):
        raise WorkflowError("研究状态与事实不一致。")
    if not all(_text(item) for item in uncertainties) or (not facts and not uncertainties):
        raise WorkflowError("无证据时须说明不确定性。")

    source_ids = set()
    for source in sources:
        if not isinstance(source, dict) or source.keys() != {"id", "title", "url"} or not all(map(_text, source.values())):
            raise WorkflowError("来源须包含编号、标题和 URL。")
        try:
            url = urlsplit(source["url"])
        except ValueError as exc:
            raise WorkflowError("来源 URL 无效。") from exc
        if url.scheme != "https" or not url.hostname or url.username is not None or source["id"] in source_ids:
            raise WorkflowError("来源必须使用 HTTPS 和唯一编号。")
        source_ids.add(source["id"])

    cited_ids = set()
    for fact in facts:
        if not isinstance(fact, dict) or fact.keys() != {"claim", "source_ids"} or not _text(fact["claim"]):
            raise WorkflowError("事实须包含陈述和来源编号。")
        ids = fact["source_ids"]
        if not isinstance(ids, list) or not ids or not all(_text(item) and item in source_ids for item in ids):
            raise WorkflowError("事实引用了缺失或无效的来源。")
        cited_ids.update(ids)
    if cited_ids != source_ids:
        raise WorkflowError("研究产物包含未引用的来源。")
    return report


def validate_evidence(report: object, evidence: list[dict[str, str]]) -> dict:
    """在拥有原始证据的角色内核对来源身份，防止模型改写链接。"""
    checked = validate_report(report)
    available = {item["id"]: (item["title"], item["url"]) for item in evidence}
    if any(available.get(row["id"]) != (row["title"], row["url"]) for row in checked["sources"]):
        raise WorkflowError("研究产物的来源与检索结果不符。")
    return checked


class ScriptedBackend:
    """离线模型替身，只从证据片段提取事实，以固定步骤演示编排。"""

    def __init__(self, steps: tuple[str, ...] = ()) -> None:
        self.steps = steps

    def complete(
        self, stage: str, *, goal: str, evidence: list[dict[str, str]], report: dict | None = None,
    ) -> tuple[dict, float]:
        if stage == "plan":
            return {"steps": self._plan(report["facts"])}, 0.0
        artifact = {
            "status": "success" if evidence else "insufficient_evidence",
            "facts": [{"claim": row["excerpt"], "source_ids": [row["id"]]} for row in evidence],
            "sources": [{key: row[key] for key in ("id", "title", "url")} for row in evidence],
            "uncertainties": [] if evidence else ["现有资料未覆盖该问题。"],
        }
        if stage == "research":
            return artifact, 0.0
        return {"report": artifact, "steps": self._plan(artifact["facts"])}, 0.0

    def _plan(self, facts: list[dict]) -> list[str]:
        if not facts:
            return ["补齐原始资料并复核证据后，再确定执行步骤。"]
        return list(self.steps or ("按已核实的资料完成目标，记录操作与结果，便于复查。",))


def _terms(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9][a-z0-9_.-]*|[\u4e00-\u9fff]+", text.casefold())
    terms = set()
    for word in words:
        if word.isascii():
            terms.add(word)
        else:
            terms.update(word[index:index + 2] for index in range(len(word) - 1))
    return terms


@dataclass
class RunMeter:
    """在编排外侧计量模型成本和工具调用，避免把计量字段混进研究契约。"""

    backend: Backend
    cost: float | None = 0.0
    tool_calls: int = 0

    def search(self, case: Case, question: str | None = None) -> list[dict[str, str]]:
        """读取同一证据池，追问时筛选和问题词项最接近的片段。"""
        self.tool_calls += 1
        evidence = [dict(row) for row in case.evidence]
        if question is None:
            return evidence
        # shortcut: 英文词项与中文二元词项依赖原词重合，遇到同义改写再接入语义检索。
        terms = _terms(question)
        scores = [len(terms & _terms(f"{row['title']} {row['excerpt']}")) for row in evidence]
        best = max(scores, default=0)
        return [row for row, score in zip(evidence, scores) if score == best] if best else []

    def complete(self, stage: str, **payload) -> dict:
        try:
            result, cost = self.backend.complete(stage, **payload)
        except InvalidCompletion as exc:
            self._record_cost(exc.cost)
            raise
        except RuntimeError:
            self.cost = None
            raise
        self._record_cost(cost)
        if not isinstance(result, dict):
            raise WorkflowError("模型须返回 JSON 对象。")
        return result

    def _record_cost(self, cost: float | None) -> None:
        self.cost = None if self.cost is None or cost is None else self.cost + cost


class ResearchAgent:
    """维护自己的只读证据池和模型，交付研究产物，无法创建审批或写文件。"""

    def __init__(self, cases: Mapping[str, Case], meter: RunMeter) -> None:
        self.cases = cases
        self.meter = meter

    def request(self, task_json: str) -> str:
        """校验任务契约后检索证据并研究，返回带任务关联 ID 的产物。"""
        try:
            task = json.loads(task_json)
        except (TypeError, json.JSONDecodeError) as exc:
            raise WorkflowError("研究任务必须是 JSON。") from exc
        if not isinstance(task, dict) or task.keys() != {"capability", "task_id", "case_id", "goal", "question"}:
            raise WorkflowError("研究任务字段不符合契约。")
        task_id, case_id, goal, question = (task[key] for key in ("task_id", "case_id", "goal", "question"))
        if task["capability"] != CAPABILITY or not all(map(_text, (task_id, case_id, goal))) or case_id not in self.cases:
            raise WorkflowError("研究能力或任务无效。")
        if question is not None and not _text(question):
            raise WorkflowError("追问必须是非空文字。")
        evidence = self.meter.search(self.cases[case_id], question)
        report = self.meter.complete("research", goal=question or goal, evidence=evidence)
        artifact = validate_evidence(report, evidence)
        return json.dumps({"task_id": task_id, "artifact": artifact}, ensure_ascii=False)


def request_research(endpoint: ResearchEndpoint, case: Case, question: str | None = None) -> dict:
    """Coordinator 仅用公开能力、任务和产物契约调用研究服务。"""
    task_id = uuid4().hex
    task = {"capability": CAPABILITY, "task_id": task_id, "case_id": case.id, "goal": case.goal, "question": question}
    try:
        response = json.loads(endpoint.request(json.dumps(task, ensure_ascii=False)))
    except (TypeError, json.JSONDecodeError) as exc:
        raise WorkflowError("研究服务返回了无效的 JSON。") from exc
    if not isinstance(response, dict) or response.keys() != {"task_id", "artifact"} or response["task_id"] != task_id:
        raise WorkflowError("研究回执和任务不匹配。")
    return validate_report(response["artifact"])
