"""测试共用的夹具：固定时钟、确定性 ID、内存存储，保证断言可复现。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone

import pytest

from association_toolkit import (
    Approver,
    CounterIds,
    JsonLogger,
    MemoryStore,
    ScriptedApprover,
    Toolkit,
    build_tools,
)

FIXED_TIME = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)

# 一个合法且能通过全部业务规则的活动草案参数（A201 容量 120、档期可用）
DRAFT_ARGS = {
    "title": "AI Agent 实战交流会",
    "room_id": "A201",
    "start_at": "2026-12-19T14:00:00+08:00",
    "duration_hours": 3,
    "attendees": 100,
    "budget_cap_yuan": 5000,
}


@pytest.fixture
def clock() -> Callable[[], datetime]:
    return lambda: FIXED_TIME


@pytest.fixture
def ids() -> CounterIds:
    return CounterIds()


@pytest.fixture
def drafts() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def idempotency() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def logger(clock) -> JsonLogger:
    return JsonLogger(clock=clock)


@pytest.fixture
def toolkit_factory(drafts, idempotency, logger, ids, clock):
    """按默认审批人（ScriptedApprover）组装 Toolkit；也可传入自定义审批人。"""

    def factory(approver: Approver | None = None, decisions=()) -> Toolkit:
        chosen = approver if approver is not None else ScriptedApprover(decisions)
        return Toolkit(
            build_tools(drafts=drafts, ids=ids),
            approver=chosen,
            logger=logger,
            idempotency=idempotency,
            clock=clock,
            new_id=ids,
        )

    return factory
