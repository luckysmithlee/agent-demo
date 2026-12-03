"""Coordinator 持有会话和写权限，Research 仅在交接期间接管研究回合。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from .cases import CASES, DEMOS, Case
from .research import (
    Backend,
    ResearchAgent,
    ResearchEndpoint,
    RunMeter,
    ScriptedBackend,
    WorkflowError,
    request_research,
    validate_evidence,
    validate_report,
)

COORDINATOR = "Coordinator Agent"
RESEARCH = "Research Agent"


def _render_plan(goal: str, report: dict, draft: dict) -> str:
    """从验证过的事实构建最终方案，引用编号同时出现在事实和资料列表中。"""
    steps = draft.get("steps")
    if not isinstance(steps, list) or not steps or not all(isinstance(step, str) and step.strip() for step in steps):
        raise WorkflowError("最终方案须包含可执行的步骤。")
    lines = [f"# {goal}", "", "## 执行步骤", ""]
    lines.extend(f"{index}. {step}" for index, step in enumerate(steps, 1))
    if report["facts"]:
        lines.extend(["", "## 已核实事实", ""])
        lines.extend(f"- {fact['claim']} [{', '.join(fact['source_ids'])}]" for fact in report["facts"])
        lines.extend(["", "## 来源", ""])
        lines.extend(f"- [{row['id']}] {row['title']} — {row['url']}" for row in report["sources"])
    if report["uncertainties"]:
        lines.extend(["", "## 待确认事项", ""])
        lines.extend(f"- {item}" for item in report["uncertainties"])
    return "\n".join(lines) + "\n"


def _coordinate(case: Case, report: dict, meter: RunMeter) -> str:
    draft = meter.complete("plan", goal=case.goal, evidence=[], report=report)
    return _render_plan(case.goal, report, draft)


@dataclass(frozen=True)
class RunOutcome:
    """一次 A/B 运行的草案与计量，失败时仍保留已观测数据。"""

    report: dict | None
    plan: str | None
    tool_calls: int
    cost: float | None
    error: str | None = None


def run_plan(case: Case, architecture: str, *, backend: Backend | None = None) -> RunOutcome:
    """运行单 Agent 或双 Agent 的方案生成路径，到达审批边界即结束。"""
    if architecture not in {"single", "dual"}:
        raise ValueError("architecture 必须是 single 或 dual。")
    meter = RunMeter(backend if backend is not None else ScriptedBackend(case.steps))
    try:
        if architecture == "dual" and case.needs_research:
            meter.tool_calls += 1  # Coordinator 把研究能力作为一次工具调用，内部检索另计。
            report = request_research(ResearchAgent({case.id: case}, meter), case)
            plan = _coordinate(case, report, meter)
        else:
            evidence = meter.search(case)
            draft = meter.complete("single", goal=case.goal, evidence=evidence)
            report = validate_evidence(draft.get("report"), evidence)
            plan = _render_plan(case.goal, report, draft)
    except (RuntimeError, WorkflowError) as exc:
        return RunOutcome(None, None, meter.tool_calls, meter.cost, str(exc))
    return RunOutcome(report, plan, meter.tool_calls, meter.cost)


def _merge_research(previous: dict, latest: dict) -> dict:
    """追问追加已确认事实，保持会话内来源编号的含义不变。"""
    sources = {source["id"]: source for source in previous["sources"]}
    for source in latest["sources"]:
        if sources.setdefault(source["id"], source) != source:
            raise WorkflowError("研究追问改变了现有来源编号的含义。")
    facts = {
        (fact["claim"], tuple(fact["source_ids"])): fact
        for fact in previous["facts"] + latest["facts"]
    }
    return validate_report({
        "status": "success" if facts else "insufficient_evidence",
        "facts": list(facts.values()),
        "sources": list(sources.values()),
        "uncertainties": list(dict.fromkeys(previous["uncertainties"] + latest["uncertainties"])),
    })


@dataclass(frozen=True)
class Approval:
    """与一次拟执行写入绑定的审批快照。"""

    id: str
    action: str
    target: str
    content: str
    impact: str
    reversible: bool

    @property
    def parameters(self) -> dict[str, str]:
        """界面显示与批准后执行同一份目标和内容。"""
        return {"path": self.target, "content": self.content}


@dataclass
class Session:
    """面向审批 UI 的当前会话状态和角色轨迹。"""

    task_id: str
    goal: str
    mode: str
    owner: str = COORDINATOR
    status: str = "researching"
    events: list[dict[str, str]] = field(default_factory=list)
    report: dict | None = None
    plan: str | None = None
    approval: Approval | None = None
    artifact: str | None = None

    def record(self, actor: str, action: str, detail: str) -> None:
        self.events.append({"actor": actor, "action": action, "detail": detail})


class Capstone:
    """驱动本地单会话练习，仅接受对当前提案的一次批准或拒绝。"""

    def __init__(self, workspace: Path, *, research: ResearchEndpoint | None = None) -> None:
        self.workspace = workspace.resolve(strict=True)
        if not self.workspace.is_dir():
            raise WorkflowError("工作区必须是已存在的目录。")
        self.research = research if research is not None else ResearchAgent(CASES, RunMeter(ScriptedBackend()))
        self.session: Session | None = None

    def start(self, task_id: str) -> None:
        """接收目标，按演示所选模式调用研究工具或转交会话。"""
        if task_id not in DEMOS:
            raise WorkflowError("请选择已提供的演示任务。")
        if self.session and self.session.status in {"researching", "pending_approval"}:
            raise WorkflowError("请先结束当前会话。")
        case, demo = CASES[task_id], DEMOS[task_id]
        session = Session(task_id, case.goal, demo["mode"])
        session.record(COORDINATOR, "接收目标", case.goal)
        if session.mode == "handoff":
            session.owner = RESEARCH
            session.record(COORDINATOR, "Handoff", "把当前研究回合与后续追问交给 Research Agent。")
        else:
            session.record(COORDINATOR, "Agent-as-Tool", "调用只读研究工具，继续持有会话控制权。")
        session.report = request_research(self.research, case)
        session.record(RESEARCH, "交付研究产物", f"状态 {session.report['status']}，事实 {len(session.report['facts'])} 条。")
        if session.mode == "agent_as_tool":
            self._request_approval(session, case)
        self.session = session

    def follow_up(self, question: str) -> None:
        """Research 持有会话时直接处理用户追问，保留本轮研究结果。"""
        session = self.session
        if session is None or session.owner != RESEARCH or session.status != "researching":
            raise WorkflowError("只有交接给 Research Agent 后才能追问。")
        question = question.strip()
        if not question or len(question) > 500:
            raise WorkflowError("请输入 1 至 500 字的追问。")
        latest = request_research(self.research, CASES[session.task_id], question)
        session.report = _merge_research(session.report, latest)
        answer = [f"{item['claim']} [{', '.join(item['source_ids'])}]" for item in latest["facts"]]
        session.record(RESEARCH, "处理追问", f"{question}\n" + "\n".join(answer + latest["uncertainties"]))

    def return_to_coordinator(self) -> None:
        """交回会话后才生成最终方案和写入提案。"""
        session = self.session
        if session is None or session.owner != RESEARCH or session.status != "researching":
            raise WorkflowError("当前没有可交回的研究会话。")
        self._request_approval(session, CASES[session.task_id], returned=True)

    def _request_approval(self, session: Session, case: Case, *, returned: bool = False) -> None:
        plan = _coordinate(case, validate_report(session.report), RunMeter(ScriptedBackend(case.steps)))
        approval_id = uuid4().hex
        target = self.workspace / f"{case.id}-{approval_id}.md"
        if returned:
            session.record(RESEARCH, "交回会话", "返回结构化研究产物，Coordinator Agent 恢复控制权。")
        session.owner, session.status, session.plan = COORDINATOR, "pending_approval", plan
        session.approval = Approval(
            approval_id, "创建 Markdown 方案", str(target), plan,
            "在本地工作区新增一份 Markdown 文件，目标已存在时写入会失败。", True,
        )
        session.record(COORDINATOR, "申请审批", "最终方案已生成，等待批准后写入。")

    def decide(self, approval_id: str, decision: str) -> None:
        """批准时原子新建审批中展示的文件，重复或过期的决定不会写入。"""
        session = self.session
        if session is None or session.status != "pending_approval" or session.approval is None:
            raise WorkflowError("没有待处理的审批。")
        approval = session.approval
        if approval.id != approval_id or decision not in {"approve", "reject"}:
            raise WorkflowError("审批编号或决定无效。")
        if decision == "reject":
            session.status = "rejected"
            session.record("用户", "拒绝写入", "方案仍可查看。")
            return

        saved = False
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.workspace) as pending:
                pending.write(approval.content)
                pending.flush()
                # 同目录硬链接原子提交整份内容，目标已经存在（包括符号链接）时拒绝覆盖。
                os.link(pending.name, approval.target)
                saved = True
        except OSError as exc:
            if not saved:
                raise WorkflowError("无法新建目标文件，审批仍待处理。") from exc
        session.status, session.artifact = "approved", approval.target
        session.record("用户", "批准写入", approval.target)
