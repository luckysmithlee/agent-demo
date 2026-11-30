"""用 JSONL 场景验收工具包：自动执行、审批门禁、幂等键与 JSON 日志。

每个案例描述一串工具调用（可选的审批决定、幂等键）、对每次调用结果的预期，以及对
终态（草案状态、幂等记录、日志事件）的预期。调用结果用子集比较：预期里写的字段必须
相等；终态里写了的字段精确比较，没写的不检查。任一案例失败时报告列出字段路径并返回
退出码 1。
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from association_toolkit import (
    CounterIds,
    JsonLogger,
    MemoryStore,
    ScriptedApprover,
    Toolkit,
    build_tools,
)

CASES_PATH = Path(__file__).with_name("toolkit_cases.jsonl")
FIXED_TIME = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)

# 样例中写 "$draft": true 即以这组合法参数为底，其余键覆盖其上，避免每条样例重复字段
DRAFT_ARGS = {
    "title": "AI Agent 实战交流会",
    "room_id": "A201",
    "start_at": "2026-12-19T14:00:00+08:00",
    "duration_hours": 3,
    "attendees": 100,
    "budget_cap_yuan": 5000,
}

# 形如 "${0.result.event_id}"：引用第 0 次调用结果中 result.event_id 的实际值
_REF_RE = re.compile(r"^\$\{(\d+)((?:\.[A-Za-z_][A-Za-z0-9_]*)+)\}$")


def resolve_refs(value: Any, outcomes: list[dict[str, Any]]) -> Any:
    """把 "${n.path.to.field}" 替换成前序调用结果里的真实值；dict / list 递归处理。"""
    if isinstance(value, str):
        match = _REF_RE.fullmatch(value)
        if match is None:
            return value
        current: Any = outcomes[int(match.group(1))]
        for part in match.group(2).split(".")[1:]:
            current = current[part]
        return current
    if isinstance(value, dict):
        return {key: resolve_refs(item, outcomes) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve_refs(item, outcomes) for item in value]
    return value


def expand_args(args: dict[str, Any]) -> dict[str, Any]:
    args = dict(args)
    if args.pop("$draft", False):
        args = {**DRAFT_ARGS, **args}
    return args


def mismatches(actual: Any, expected: Any, path: str, *, subset: bool) -> list[str]:
    """比较 actual 与 expected，返回不一致的字段路径。

    subset=True：expected 中的每个字段都必须在 actual 中出现且相等，列表按前缀比较，
    适合只关心少数关键字段的调用结果。subset=False：字典键集与列表长度都必须一致，
    适合对某个终态字段做精确断言。
    """
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return [path]
        if not subset and set(actual) != set(expected):
            return [path]
        failed: list[str] = []
        for key, sub_expected in expected.items():
            if key not in actual:
                failed.append(f"{path}.{key}")
            else:
                failed.extend(mismatches(actual[key], sub_expected, f"{path}.{key}", subset=subset))
        return failed
    if isinstance(expected, list):
        if not isinstance(actual, list) or (len(actual) < len(expected) if subset else len(actual) != len(expected)):
            return [path]
        failed = []
        for index, sub_expected in enumerate(expected):
            failed.extend(mismatches(actual[index], sub_expected, f"{path}[{index}]", subset=subset))
        return failed
    return [] if actual == expected else [path]


def compare_state(state: dict[str, Any], expected: dict[str, Any]) -> list[str]:
    """终态比较：样例里写了的顶层字段必须精确相等；没写的字段不检查，方便按需断言。"""
    failed: list[str] = []
    for key, sub_expected in expected.items():
        if key not in state:
            failed.append(f"expect.{key}")
        else:
            failed.extend(mismatches(state[key], sub_expected, f"expect.{key}", subset=False))
    return failed


def run_case(case: dict[str, Any]) -> list[str]:
    """在全新的内存存储上回放一个案例，返回未通过的字段路径列表（空列表表示通过）。"""
    ids = CounterIds()
    clock = lambda: FIXED_TIME  # noqa: E731 - 固定时钟让时间戳可复现
    logger = JsonLogger(clock=clock)
    drafts, idempotency = MemoryStore(), MemoryStore()
    approver = ScriptedApprover(case.get("decisions", []))
    toolkit = Toolkit(
        build_tools(drafts=drafts, ids=ids),
        approver=approver,
        logger=logger,
        idempotency=idempotency,
        clock=clock,
        new_id=ids,
    )

    failed: list[str] = []
    outcomes: list[dict[str, Any]] = []
    for index, call in enumerate(case["calls"]):
        args = expand_args(resolve_refs(call.get("args", {}), outcomes))
        outcome = toolkit.call(
            call["tool"], args,
            idempotency_key=call.get("idempotency_key"),
            trace_id=call.get("trace_id", case.get("trace_id")),
            max_attempts=call.get("max_attempts", 1),
        )
        outcomes.append(outcome.model_dump(mode="json"))
        expected = resolve_refs(call.get("expect", {}), outcomes)
        failed.extend(mismatches(outcomes[-1], expected, f"calls[{index}]", subset=True))

    for index, step in enumerate(case.get("resolve", [])):
        pending = toolkit.pending_approvals()
        if not pending:
            failed.append(f"resolve[{index}]: 没有待审批申请")
            break
        outcome = toolkit.resolve_approval(
            pending[0]["approval_id"], step["decision"], actor=step.get("actor", "eval"),
            trace_id=case.get("trace_id"),
        )
        failed.extend(
            mismatches(outcome.model_dump(mode="json"), step.get("expect", {}), f"resolve[{index}]", subset=True)
        )

    state = {
        "approver_consulted": approver.consulted,
        "draft_statuses": [drafts.get(key)["status"] for key in drafts.keys()],
        "idempotency": {key: idempotency.get(key)["state"] for key in idempotency.keys()},
        "tool_call_statuses": [record["status"] for record in logger.records if record["event"] == "tool.call"],
        "log_events": [record["event"] for record in logger.records],
    }
    failed.extend(compare_state(state, case.get("expect", {})))
    return failed


def run_eval(path: Path = CASES_PATH) -> dict[str, Any]:
    """运行全部案例，输出总数、通过数和每个案例的失败字段。"""
    results = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        case = json.loads(line)
        results.append({"id": case["id"], "failed_fields": run_case(case)})
    if not results:
        raise ValueError("评测集至少需要一个案例")
    return {
        "total": len(results),
        "passed": sum(not case["failed_fields"] for case in results),
        "cases": results,
    }


if __name__ == "__main__":
    report = run_eval()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["passed"] == report["total"] else 1)
