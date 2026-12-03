"""在同一批任务和同一证据池上比较单 Agent 与双 Agent。"""

from __future__ import annotations

from statistics import mean
from time import perf_counter
from typing import TYPE_CHECKING

from .cases import CASES, Case
from .workflow import run_plan

if TYPE_CHECKING:
    from .research import Backend


def _normalize(text: str) -> str:
    return " ".join(text.casefold().replace('"', "'").split())


def score_citations(case: Case, report: dict) -> tuple[bool, float]:
    """返回是否全部通过和必答事实支持率。无引用、错引或来源被替换均不能通过。"""
    # 来源不仅要有同名编号，还必须指向原始证据，避免伪造链接冒用真实编号。
    canonical = {item["id"]: (item["title"], item["url"]) for item in case.evidence}
    sources = report["sources"]
    verified = {
        item["id"] for item in sources
        if canonical.get(item["id"]) == (item["title"], item["url"])
    }
    facts = [(_normalize(item["claim"]), set(item["source_ids"])) for item in report["facts"]]
    references_valid = len(verified) == len(sources) and all(ids and ids <= verified for _, ids in facts)

    # 每条必答事实只接受与它对应的证据编号。只检查“包含正确编号”会让同一结论
    # 混入无关引用后仍然得分，所以这里要求该 claim 的引用集合与事实来源完全一致。
    matched = 0
    for expected in case.expected:
        source_ids = {expected.source_id}
        if any(
            source_ids == ids
            and source_ids <= verified
            and all(_normalize(word) in text for word in expected.keywords)
            for text, ids in facts
        ):
            matched += 1
    return references_valid and matched == len(case.expected), matched / len(case.expected)


def evaluate(backend: Backend | None = None) -> dict:
    """依次运行 20 对任务。交替执行顺序，减少固定先跑某组造成的偏差。"""
    rows: list[dict] = []
    arms = ("single", "dual")
    for index, case in enumerate(CASES.values()):
        order = arms if index % 2 == 0 else arms[::-1]
        for arm in order:
            start = perf_counter()
            try:
                result = run_plan(case, arm, backend=backend)
            except Exception as exc:
                # 某一组的任务失败后，另一组仍得执行，配对和失败分母保持完整。
                error = type(exc).__name__
                report = plan = cost = tool_calls = None
            else:
                report, plan, error = result.report, result.plan, result.error
                cost, tool_calls = result.cost, result.tool_calls
            latency = (perf_counter() - start) * 1000

            success, accuracy = False, 0.0
            if not error and report and plan and plan.strip() and report["status"] == "success":
                success, accuracy = score_citations(case, report)
            rows.append({
                "task_id": case.id,
                "arm": arm,
                "success": success,
                "cost": cost,
                "latency": latency,
                "citation_accuracy": accuracy,
                "tool_calls": tool_calls,
                "error": error,
                "report": report,
                "plan": plan,
            })

    metrics = {arm: _aggregate([row for row in rows if row["arm"] == arm]) for arm in arms}
    delta = {}
    for metric, single in metrics["single"].items():
        dual = metrics["dual"][metric]
        delta[metric] = dual - single if dual is not None and single is not None else None
    return {
        "mode": "scripted" if backend is None else "live",
        "tasks": len(CASES),
        "metrics": metrics,
        "delta": delta,
        "rows": rows,
    }


def _aggregate(rows: list[dict]) -> dict[str, float | None]:
    """成本按美元，延迟按毫秒，五个指标均以本组全体任务为分母。"""
    values = {}
    for metric in ("success_rate", "cost", "latency", "citation_accuracy", "tool_calls"):
        field = "success" if metric == "success_rate" else metric
        observed = [row[field] for row in rows]
        # 用量缺失时保留未知，避免把已产生但未计量的费用写成零。
        values[metric] = mean(observed) if all(value is not None for value in observed) else None
    return values
