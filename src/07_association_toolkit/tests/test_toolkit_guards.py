"""Tool 审查清单中的运行时守卫：超时、重试上限、in_progress 防双写、结果截断、trace。"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

import pytest

from association_toolkit import (
    MAX_ATTEMPTS,
    CounterIds,
    JsonLogger,
    MemoryStore,
    ResultModel,
    ScriptedApprover,
    Tool,
    ToolError,
    Toolkit,
    build_tools,
    limit_result,
)
from association_toolkit.schemas import ArgsModel

EVENT = "evt_000000000001"
DRAFT_ARGS = {
    "title": "AI Agent 实战交流会", "room_id": "A201", "start_at": "2026-12-19T14:00:00+08:00",
    "duration_hours": 3, "attendees": 100,
}


class ProbeResult(ResultModel):
    value: str


class SlowArgs(ArgsModel):
    pass


def make_toolkit(
    extra: tuple[Tool, ...] = (),
    *,
    decisions=(),
    drafts: MemoryStore,
    idempotency: MemoryStore,
    logger: JsonLogger,
    ids: CounterIds,
    clock,
    **options: Any,
) -> Toolkit:
    """在五个真实工具之外追加测试探针工具。"""
    tools = [*build_tools(drafts=drafts, ids=ids).values(), *extra]
    return Toolkit(
        tools, approver=ScriptedApprover(decisions), logger=logger, idempotency=idempotency,
        clock=clock, new_id=ids, **options,
    )


# ---------------------------------------------------------------- timeout


def test_read_tool_timeout_is_a_retryable_error(drafts, idempotency, logger, ids, clock):
    def slow(args, ctx):
        time.sleep(0.15)
        return ProbeResult(value="too late")

    toolkit = make_toolkit(
        (Tool("slow_probe", "测试用慢工具", SlowArgs, slow, timeout_s=0.05),),
        drafts=drafts, idempotency=idempotency, logger=logger, ids=ids, clock=clock,
    )
    outcome = toolkit.call("slow_probe", {})
    assert outcome.status == "error" and outcome.error.code == "timeout"
    assert outcome.error.retryable is True and outcome.attempts == 1
    record = logger.records[-1]
    assert record["duration_ms"] >= 50 and record["attempt"] == 1
    assert idempotency.keys() == []  # 只读工具不涉及幂等记录


# ---------------------------------------------------------------- retry 有上限


def test_retry_only_applies_to_retryable_errors_and_stops_at_the_cap(drafts, idempotency, logger, ids, clock):
    state = {"failures_left": 0, "runs": 0}

    def flaky(args, ctx):
        state["runs"] += 1
        if state["failures_left"]:
            state["failures_left"] -= 1
            raise ToolError("timeout", "瞬时超时", retryable=True)
        return ProbeResult(value="recovered")

    probe = Tool("flaky_probe", "先超时一次再成功", SlowArgs, flaky)
    toolkit = make_toolkit((probe,), drafts=drafts, idempotency=idempotency, logger=logger, ids=ids, clock=clock)

    state["failures_left"] = 1
    single = toolkit.call("flaky_probe", {})
    assert single.status == "error" and single.attempts == 1 and state["runs"] == 1  # 默认不重试

    state["failures_left"] = 1
    recovered = toolkit.call("flaky_probe", {}, max_attempts=3)
    assert recovered.status == "ok" and recovered.attempts == 2 and recovered.result == {"value": "recovered"}
    assert state["runs"] == 3
    retries = [record for record in logger.records if record["event"] == "tool.retry"]
    assert len(retries) == 1 and retries[0]["attempt"] == 1 and retries[0]["next_attempt"] == 2

    for bad in (0, MAX_ATTEMPTS + 1):
        with pytest.raises(ValueError):
            toolkit.call("flaky_probe", {}, max_attempts=bad)
    assert MAX_ATTEMPTS == 5


def test_business_rule_errors_are_never_retried(drafts, idempotency, logger, ids, clock):
    toolkit = make_toolkit(drafts=drafts, idempotency=idempotency, logger=logger, ids=ids, clock=clock)
    outcome = toolkit.call("create_event_draft", {**DRAFT_ARGS, "room_id": "C303"}, idempotency_key="k", max_attempts=3)
    assert outcome.status == "error" and outcome.error.code == "capacity_exceeded"
    assert outcome.error.retryable is False and outcome.attempts == 1
    assert not [record for record in logger.records if record["event"] == "tool.retry"]


# ---------------------------------------------------------------- 写操作超时：in_progress 与后台收尾


def test_write_timeout_keeps_in_progress_then_settles_late(drafts, idempotency, logger, ids, clock):
    release = threading.Event()
    runs = []

    def blocked(args, ctx):
        runs.append(1)
        release.wait(timeout=2)
        return ProbeResult(value="done late")

    probe = Tool(
        "blocked_probe", "写操作：阻塞直到测试放行", SlowArgs, blocked,
        mutating=True, timeout_s=0.05,
    )
    toolkit = make_toolkit((probe,), drafts=drafts, idempotency=idempotency, logger=logger, ids=ids, clock=clock)

    first = toolkit.call("blocked_probe", {}, idempotency_key="w-1")
    assert first.status == "error" and first.error.code == "timeout"
    assert first.error.retryable is False  # 写操作结果未知，不能自动重试
    assert idempotency.get("w-1")["state"] == "in_progress"

    # 超时后立刻重试：看到 in_progress，处理器不会再次运行
    second = toolkit.call("blocked_probe", {}, idempotency_key="w-1", max_attempts=3)
    assert second.status == "error" and second.error.code == "in_progress" and second.attempts == 1
    assert len(runs) == 1

    # 后台处理器结束后，回调把结果落回记录；之后同一键重试得到 replayed
    release.set()
    deadline = time.time() + 2
    while time.time() < deadline and (idempotency.get("w-1") or {}).get("state") != "completed":
        time.sleep(0.01)
    assert idempotency.get("w-1")["state"] == "completed"
    assert idempotency.get("w-1")["result"] == {"value": "done late"}
    assert [r["event"] for r in logger.records].count("tool.late_completion") == 1

    third = toolkit.call("blocked_probe", {}, idempotency_key="w-1")
    assert third.status == "replayed" and third.result == {"value": "done late"}
    assert len(runs) == 1


# ---------------------------------------------------------------- result 大小受控


def test_large_results_are_replaced_by_a_preview(drafts, idempotency, logger, ids, clock):
    toolkit = make_toolkit(
        drafts=drafts, idempotency=idempotency, logger=logger, ids=ids, clock=clock, max_result_chars=300,
    )
    outcome = toolkit.call("search_docs", {"query": "活动", "limit": 20})
    assert outcome.status == "ok" and outcome.result_truncated is True
    assert outcome.result["truncated"] is True and outcome.result["total_chars"] > 300
    assert outcome.result["preview"].startswith('{"query"') and outcome.result["preview"].endswith("…")
    assert len(json.dumps(outcome.result, ensure_ascii=False)) <= 300  # 包装后的整体长度也不超过上限
    assert logger.records[-1]["result_truncated"] is True

    small = toolkit.call("get_room", {"room_id": "A201"})
    assert small.result_truncated is False and small.result["room"]["capacity"] == 120


def test_limit_result_copies_small_results_and_marks_large_ones():
    original = {"a": 1}
    kept, truncated = limit_result(original, 100)
    assert kept == {"a": 1} and kept is not original and truncated is False
    clipped, truncated = limit_result({"big": "x" * 500}, 100)
    assert truncated is True and clipped["total_chars"] == 511
    assert len(json.dumps(clipped, ensure_ascii=False)) <= 100 and clipped["preview"].endswith("…")
    # 上限极小时预览退化为空字符串，但包装字段仍然完整
    tiny, truncated = limit_result({"big": "x" * 500}, 60)
    assert truncated is True and tiny["preview"].endswith("…")


def test_toolkit_rejects_unusable_limits(drafts, idempotency, logger, ids, clock):
    with pytest.raises(ValueError):
        make_toolkit(drafts=drafts, idempotency=idempotency, logger=logger, ids=ids, clock=clock, max_result_chars=10)
    with pytest.raises(ValueError):
        make_toolkit(drafts=drafts, idempotency=idempotency, logger=logger, ids=ids, clock=clock, retry_backoff_s=-1)


# ---------------------------------------------------------------- trace


def test_trace_id_ties_calls_and_approval_decisions_together(drafts, idempotency, logger, ids, clock):
    toolkit = make_toolkit(
        decisions=["pending"], drafts=drafts, idempotency=idempotency, logger=logger, ids=ids, clock=clock,
    )
    toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="draft-1", trace_id="turn-7")
    pending = toolkit.call("publish_event", {"event_id": EVENT}, idempotency_key="publish-1", trace_id="turn-7")
    resolved = toolkit.resolve_approval(pending.approval_id, "approved", actor="秘书长", trace_id="turn-7")

    assert pending.trace_id == resolved.trace_id == "turn-7"
    assert all(record["trace_id"] == "turn-7" for record in logger.records)
    traced_events = [record["event"] for record in logger.records]
    assert traced_events.count("approval.decided") == 2
