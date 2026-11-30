"""五个工具的处理逻辑：搜索排序、会议室查询、预算计算、草案校验与发布状态。"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from association_toolkit import (
    CounterIds,
    MemoryStore,
    Tool,
    ToolContext,
    ToolError,
    build_tools,
)
from association_toolkit.schemas import EstimateBudgetArgs, PublishEventArgs
from association_toolkit.tools import search_terms

# 一个合法且能通过全部业务规则的活动草案参数（A201 容量 120、档期可用）
DRAFT_ARGS = {
    "title": "AI Agent 实战交流会",
    "room_id": "A201",
    "start_at": "2026-12-19T14:00:00+08:00",
    "duration_hours": 3,
    "attendees": 100,
    "budget_cap_yuan": 5000,
}
EXECUTED_AT = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)


def invoke(tools, name, raw_args, approval_id=None):
    """绕过 Toolkit 直接调用处理器，专注测试工具本身的业务规则。"""
    tool = tools[name]
    parsed = tool.parse(raw_args)
    context = ToolContext(
        call_id="call_1", approval_id=approval_id, idempotency_key="key", executed_at=EXECUTED_AT,
    )
    return tool.handler(parsed, context)


def test_search_terms_weight_words_and_add_bigrams_for_chinese():
    terms = dict(search_terms("PostgreSQL 审批流程"))
    assert terms["postgresql"] == 2
    assert terms["审批流程"] == 3
    assert terms["审批"] == 1 and terms["批流"] == 1 and terms["流程"] == 1


def test_search_ranks_title_matches_first_and_respects_limit():
    tools = build_tools(drafts=MemoryStore())
    result = invoke(tools, "search_docs", {"query": "审批 流程", "limit": 2})
    assert [hit.doc_id for hit in result.hits] == ["doc-01", "doc-03"]
    assert result.hits[0].matched_terms == ["审批", "流程"]
    assert result.hits[0].score > result.hits[1].score
    assert len(result.hits) == 2


def test_search_without_match_returns_empty_list_instead_of_error():
    tools = build_tools(drafts=MemoryStore())
    assert invoke(tools, "search_docs", {"query": "quantum"}).hits == []


def test_get_room_returns_registered_details():
    tools = build_tools(drafts=MemoryStore())
    room = invoke(tools, "get_room", {"room_id": " b105 "}).room
    assert (room.room_id, room.capacity, room.available) == ("B105", 60, False)


def test_get_room_unknown_id_is_a_tool_error_with_code():
    tools = build_tools(drafts=MemoryStore())
    with pytest.raises(ToolError) as excinfo:
        invoke(tools, "get_room", {"room_id": "Z999"})
    assert excinfo.value.code == "room_not_found"


def test_estimate_budget_sums_line_items_and_rounds_contingency_up():
    tools = build_tools(drafts=MemoryStore())
    # 100 人 × 3 小时 A201：场地 900，茶歇 1500，物料 800，预留 ceil(3200 × 10%) = 320
    result = invoke(tools, "estimate_budget", {"attendees": 100, "duration_hours": 3, "room_id": "A201"})
    assert result.breakdown_yuan == {
        "venue_fee": 900, "tea_break": 1500, "materials": 800, "contingency": 320,
    }
    assert result.total_yuan == 3520
    assert result.per_person_yuan == 36


def test_estimate_budget_uses_default_rate_and_ceiling_for_odd_amounts():
    tools = build_tools(drafts=MemoryStore())
    # 7 人 × 1 小时标准费率 200：200 + 105 + 56 = 361，预留 ceil(36.1) = 37，人均 ceil(398 / 7) = 57
    result = invoke(tools, "estimate_budget", {"attendees": 7, "duration_hours": 1})
    assert result.room_id is None
    assert (result.breakdown_yuan["contingency"], result.total_yuan, result.per_person_yuan) == (37, 398, 57)


def test_estimate_budget_half_hour_uses_decimal_not_float():
    tools = build_tools(drafts=MemoryStore())
    result = invoke(tools, "estimate_budget", {"attendees": 1, "duration_hours": 0.5, "room_id": "C303"})
    assert result.breakdown_yuan["venue_fee"] == 40


def test_create_draft_stores_record_and_compares_budget_cap():
    drafts = MemoryStore()
    tools = build_tools(drafts=drafts, ids=CounterIds())
    result = invoke(tools, "create_event_draft", DRAFT_ARGS)
    assert result.event_id == "evt_000000000001"
    assert result.estimated_total_yuan == 3520
    assert result.within_budget is True
    stored = drafts.get("evt_000000000001")
    assert stored["status"] == "draft" and stored["title"] == DRAFT_ARGS["title"]
    assert stored["start_at"] == "2026-12-19T14:00:00+08:00"
    assert stored["created_at"] == "2026-12-10T09:00:00+00:00"

    tight = invoke(tools, "create_event_draft", {**DRAFT_ARGS, "budget_cap_yuan": 3000})
    assert tight.within_budget is False
    uncapped = invoke(tools, "create_event_draft", {**DRAFT_ARGS, "budget_cap_yuan": None})
    assert uncapped.within_budget is None


@pytest.mark.parametrize(
    "room_id, attendees, code",
    [
        ("B105", 30, "room_unavailable"),
        ("C303", 100, "capacity_exceeded"),
        ("Z999", 10, "room_not_found"),
    ],
)
def test_create_draft_rejects_rooms_before_writing_anything(room_id, attendees, code):
    drafts = MemoryStore()
    tools = build_tools(drafts=drafts, ids=CounterIds())
    with pytest.raises(ToolError) as excinfo:
        invoke(tools, "create_event_draft", {**DRAFT_ARGS, "room_id": room_id, "attendees": attendees})
    assert excinfo.value.code == code
    assert drafts.keys() == []


def test_create_draft_rejects_start_time_in_the_past_as_server_side_rule():
    # schema 只能校验"带时区的日期"，"必须晚于现在"依赖时钟，只能在处理器里检查
    drafts = MemoryStore()
    tools = build_tools(drafts=drafts, ids=CounterIds())
    past = {**DRAFT_ARGS, "start_at": "2026-12-10T09:00:00+00:00"}  # 等于 EXECUTED_AT，不晚于当前时间
    with pytest.raises(ToolError) as excinfo:
        invoke(tools, "create_event_draft", past)
    assert excinfo.value.code == "start_in_past" and excinfo.value.retryable is False
    assert drafts.keys() == []
    assert invoke(tools, "create_event_draft", DRAFT_ARGS).status == "draft"  # 未来时间仍可通过


def test_publish_requires_approval_id_and_existing_draft():
    drafts = MemoryStore()
    tools = build_tools(drafts=drafts, ids=CounterIds())
    draft = invoke(tools, "create_event_draft", DRAFT_ARGS)

    with pytest.raises(RuntimeError):
        invoke(tools, "publish_event", {"event_id": draft.event_id})
    with pytest.raises(ToolError) as excinfo:
        invoke(tools, "publish_event", {"event_id": "evt_000000000009"}, approval_id="apr_1")
    assert excinfo.value.code == "event_not_found"


def test_publish_marks_draft_published_once():
    drafts = MemoryStore()
    tools = build_tools(drafts=drafts, ids=CounterIds())
    draft = invoke(tools, "create_event_draft", DRAFT_ARGS)

    result = invoke(tools, "publish_event", {"event_id": draft.event_id}, approval_id="apr_1")
    assert result.status == "published" and result.channel == "simulated"
    assert result.approval_id == "apr_1" and result.published_at == EXECUTED_AT
    assert drafts.get(draft.event_id)["status"] == "published"
    assert drafts.get(draft.event_id)["approval_id"] == "apr_1"

    with pytest.raises(ToolError) as excinfo:
        invoke(tools, "publish_event", {"event_id": draft.event_id}, approval_id="apr_2")
    assert excinfo.value.code == "already_published"


def test_policy_flags_are_declared_on_the_registry_not_in_handlers():
    tools = build_tools(drafts=MemoryStore())
    assert [name for name, tool in tools.items() if tool.mutating] == ["create_event_draft", "publish_event"]
    assert [name for name, tool in tools.items() if tool.requires_approval] == ["publish_event"]
    assert tools["publish_event"].spec()["idempotency_key"] == "required"
    assert tools["get_room"].spec()["idempotency_key"] == "not_required"


def test_tool_refuses_approval_flag_without_side_effects():
    with pytest.raises(ValueError):
        Tool("ghost", "只读却要求审批", EstimateBudgetArgs, lambda args, ctx: args, requires_approval=True)


def test_tool_timeout_is_positive_and_exposed_in_spec():
    with pytest.raises(ValueError):
        Tool("ghost", "超时为 0", EstimateBudgetArgs, lambda args, ctx: args, timeout_s=0)
    tools = build_tools(drafts=MemoryStore())
    assert tools["get_room"].timeout_s == 5.0
    assert tools["publish_event"].spec()["timeout_s"] == 5.0


def test_tool_error_is_not_retryable_unless_stated():
    assert ToolError("x", "默认不可重试").retryable is False
    assert ToolError("timeout", "瞬时错误", retryable=True).retryable is True


def test_descriptions_state_what_the_tool_does_not_do():
    tools = build_tools(drafts=MemoryStore())
    assert "不访问互联网" in tools["search_docs"].description
    assert "不预订" in tools["get_room"].description
    assert "不含餐饮" in tools["estimate_budget"].description
    assert "不发送真实通知" in tools["publish_event"].description


def test_summarizers_describe_the_request_in_one_line():
    tools = build_tools(drafts=MemoryStore())
    create = tools["create_event_draft"]
    draft_summary = create.summary(create.parse(DRAFT_ARGS))
    assert "AI Agent 实战交流会" in draft_summary and "100 人" in draft_summary
    publish_summary = tools["publish_event"].summary(PublishEventArgs(event_id="evt_000000000001"))
    assert "evt_000000000001" in publish_summary and "草案不存在" in publish_summary
