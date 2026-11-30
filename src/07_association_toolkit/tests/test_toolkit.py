"""Toolkit 的统一流程：自动执行、审批门禁、幂等键、JSON 日志。"""

from __future__ import annotations

import json

import pytest

from association_toolkit import ScriptedApprover, StaticApprover, UnknownApprovalError
from association_toolkit.toolkit import request_fingerprint

# 一个合法且能通过全部业务规则的活动草案参数（A201 容量 120、档期可用）
DRAFT_ARGS = {
    "title": "AI Agent 实战交流会",
    "room_id": "A201",
    "start_at": "2026-12-19T14:00:00+08:00",
    "duration_hours": 3,
    "attendees": 100,
    "budget_cap_yuan": 5000,
}
EVENT = "evt_000000000001"  # CounterIds 生成的第一个活动编号


# ---------------------------------------------------------------- 自动执行与审批门禁


def test_first_four_tools_execute_without_consulting_the_approver(toolkit_factory):
    approver = ScriptedApprover()  # 没有任何预设决定：一旦被咨询就会抛错
    toolkit = toolkit_factory(approver)
    outcomes = [
        toolkit.call("search_docs", {"query": "审批"}),
        toolkit.call("get_room", {"room_id": "A201"}),
        toolkit.call("estimate_budget", {"attendees": 100, "duration_hours": 3, "room_id": "A201"}),
        toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="draft-1"),
    ]
    assert [outcome.status for outcome in outcomes] == ["ok", "ok", "ok", "ok"]
    assert approver.consulted == 0


def test_publish_is_rejected_without_touching_the_draft(toolkit_factory, drafts, idempotency):
    toolkit = toolkit_factory(decisions=["rejected"])
    toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="draft-1")

    outcome = toolkit.call("publish_event", {"event_id": EVENT}, idempotency_key="publish-1")
    assert outcome.status == "rejected" and outcome.result is None
    assert drafts.get(EVENT)["status"] == "draft"
    # 拒绝后释放幂等键：修正后可以用同一个键重新申请
    assert idempotency.get("publish-1") is None


def test_publish_executes_when_approver_approves_immediately(toolkit_factory, drafts):
    toolkit = toolkit_factory(decisions=["approved"])
    toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="draft-1")

    outcome = toolkit.call("publish_event", {"event_id": EVENT}, idempotency_key="publish-1")
    assert outcome.status == "ok" and outcome.approval_id == "apr_000000000001"
    assert outcome.result["status"] == "published"
    assert drafts.get(EVENT)["status"] == "published"
    assert drafts.get(EVENT)["approval_id"] == outcome.approval_id


def test_pending_approval_is_resumed_by_resolve_approval(toolkit_factory, drafts, idempotency):
    toolkit = toolkit_factory(decisions=["pending"])
    toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="draft-1")

    first = toolkit.call("publish_event", {"event_id": EVENT}, idempotency_key="publish-1")
    assert first.status == "pending_approval" and first.approval_id == "apr_000000000001"
    assert drafts.get(EVENT)["status"] == "draft"
    assert idempotency.get("publish-1")["state"] == "pending"
    assert toolkit.pending_approvals() == [{
        "approval_id": "apr_000000000001",
        "tool": "publish_event",
        "summary": "发布活动《AI Agent 实战交流会》（evt_000000000001，2026-12-19T14:00，A201，100 人，预计 3520 元）",
        "idempotency_key": "publish-1",
        "args": {"event_id": EVENT},
    }]

    # 审批人稍后在另一个流程里批准
    resolved = toolkit.resolve_approval(first.approval_id, "approved", actor="秘书长")
    assert resolved.status == "ok" and resolved.approval_id == first.approval_id
    assert drafts.get(EVENT)["status"] == "published"
    assert idempotency.get("publish-1")["state"] == "completed"
    assert toolkit.pending_approvals() == []

    # 同一申请只能处理一次
    with pytest.raises(UnknownApprovalError):
        toolkit.resolve_approval(first.approval_id, "approved", actor="秘书长")


def test_rejecting_a_pending_approval_discards_it_and_frees_the_key(toolkit_factory, drafts, idempotency):
    toolkit = toolkit_factory(decisions=["pending", "pending"])
    toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="draft-1")
    first = toolkit.call("publish_event", {"event_id": EVENT}, idempotency_key="publish-1")

    resolved = toolkit.resolve_approval(first.approval_id, "rejected", actor="秘书长")
    assert resolved.status == "rejected"
    assert drafts.get(EVENT)["status"] == "draft"
    assert idempotency.get("publish-1") is None

    # 再次申请会得到新的 approval_id，而不是复用已处理的申请
    second = toolkit.call("publish_event", {"event_id": EVENT}, idempotency_key="publish-1")
    assert second.status == "pending_approval" and second.approval_id == "apr_000000000002"


def test_duplicate_call_while_pending_returns_the_same_approval(toolkit_factory):
    toolkit = toolkit_factory(decisions=["pending", "pending"])
    toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="draft-1")
    first = toolkit.call("publish_event", {"event_id": EVENT}, idempotency_key="publish-1")
    second = toolkit.call("publish_event", {"event_id": EVENT}, idempotency_key="publish-1")
    assert second.status == "pending_approval"
    assert second.approval_id == first.approval_id
    assert len(toolkit.pending_approvals()) == 1


def test_approver_returning_garbage_is_a_programming_error(toolkit_factory):
    toolkit = toolkit_factory(approver=StaticApprover("maybe"))  # type: ignore[arg-type]
    toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="draft-1")
    with pytest.raises(TypeError):
        toolkit.call("publish_event", {"event_id": EVENT}, idempotency_key="publish-1")


# ---------------------------------------------------------------- 幂等键


def test_write_tools_require_an_idempotency_key(toolkit_factory, drafts):
    toolkit = toolkit_factory()
    for name, args in (("create_event_draft", DRAFT_ARGS), ("publish_event", {"event_id": EVENT})):
        outcome = toolkit.call(name, args)
        assert outcome.status == "invalid"
        assert outcome.error.code == "missing_idempotency_key"
    assert drafts.keys() == []


def test_idempotency_key_format_is_validated(toolkit_factory):
    toolkit = toolkit_factory()
    outcome = toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="-bad key")
    assert outcome.status == "invalid" and outcome.error.code == "invalid_idempotency_key"


def test_same_key_and_args_replay_without_reexecuting(toolkit_factory, drafts):
    toolkit = toolkit_factory()
    first = toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="draft-1")
    second = toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="draft-1")
    assert first.status == "ok" and second.status == "replayed"
    assert second.result == first.result
    assert drafts.keys() == [EVENT]  # 只有一个草案，处理器没有被再次执行


def test_same_key_with_different_args_is_a_conflict(toolkit_factory, drafts):
    toolkit = toolkit_factory()
    toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="draft-1")
    outcome = toolkit.call("create_event_draft", {**DRAFT_ARGS, "attendees": 80}, idempotency_key="draft-1")
    assert outcome.status == "invalid" and outcome.error.code == "idempotency_conflict"
    assert drafts.keys() == [EVENT]


def test_key_cannot_be_reused_across_tools(toolkit_factory):
    toolkit = toolkit_factory()
    toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="shared")
    outcome = toolkit.call("publish_event", {"event_id": EVENT}, idempotency_key="shared")
    assert outcome.status == "invalid" and outcome.error.code == "idempotency_conflict"


def test_business_rule_failure_releases_the_key_for_a_corrected_retry(toolkit_factory, drafts):
    toolkit = toolkit_factory()
    outcome = toolkit.call("create_event_draft", {**DRAFT_ARGS, "room_id": "C303"}, idempotency_key="draft-1")
    assert outcome.status == "error" and outcome.error.code == "capacity_exceeded"
    assert drafts.keys() == []
    retry = toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="draft-1")
    assert retry.status == "ok" and drafts.keys() == [EVENT]


def test_fingerprint_ignores_argument_order_but_not_values():
    a = request_fingerprint("get_room", {"room_id": "A201", "x": 1})
    b = request_fingerprint("get_room", {"x": 1, "room_id": "A201"})
    c = request_fingerprint("get_room", {"room_id": "A202", "x": 1})
    d = request_fingerprint("estimate_budget", {"room_id": "A201", "x": 1})
    assert a == b and a != c and a != d


# ---------------------------------------------------------------- 参数与未知工具


def test_invalid_arguments_are_reported_with_field_details(toolkit_factory):
    toolkit = toolkit_factory()
    outcome = toolkit.call("estimate_budget", {"attendees": 0, "duration_hours": 1, "extra": True})
    assert outcome.status == "invalid" and outcome.error.code == "validation"
    assert {detail["field"] for detail in outcome.error.details} == {"attendees", "extra"}
    assert outcome.result is None


def test_invalid_arguments_never_touch_the_idempotency_store(toolkit_factory, idempotency):
    toolkit = toolkit_factory()
    toolkit.call("create_event_draft", {**DRAFT_ARGS, "attendees": 0}, idempotency_key="draft-1")
    assert idempotency.keys() == []


def test_unknown_tool_is_invalid_not_a_crash(toolkit_factory):
    toolkit = toolkit_factory()
    outcome = toolkit.call("delete_everything", {})
    assert outcome.status == "invalid" and outcome.error.code == "unknown_tool"


# ---------------------------------------------------------------- JSON 日志


def test_every_call_writes_exactly_one_json_log_record(toolkit_factory, logger, drafts):
    toolkit = toolkit_factory(decisions=["pending"])
    toolkit.call("get_room", {"room_id": "A201"})
    toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="draft-1")
    pending = toolkit.call("publish_event", {"event_id": EVENT}, idempotency_key="publish-1")
    toolkit.resolve_approval(pending.approval_id, "approved", actor="秘书长")

    calls = [record for record in logger.records if record["event"] == "tool.call"]
    assert [record["status"] for record in calls] == ["ok", "ok", "pending_approval", "ok"]
    assert [record["tool"] for record in calls] == ["get_room", "create_event_draft", "publish_event", "publish_event"]
    for record in calls:
        # 每条记录都能独立序列化成一行 JSON，并且能反解析回来
        assert json.loads(json.dumps(record, ensure_ascii=False))["call_id"] == record["call_id"]
        assert {"ts", "event", "tool", "status", "args", "result", "error", "duration_ms"} <= set(record)
        assert isinstance(record["duration_ms"], float)

    events = [record["event"] for record in logger.records]
    assert events.count("approval.requested") == 1
    assert events.count("approval.decided") == 2  # 一次 pending，一次 resolve 时的 approved


def test_log_records_correlate_approval_decisions_with_calls(logger, toolkit_factory):
    toolkit = toolkit_factory(decisions=["approved"])
    toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="draft-1")
    outcome = toolkit.call("publish_event", {"event_id": EVENT}, idempotency_key="publish-1")

    decided = [r for r in logger.records if r["event"] == "approval.decided"][0]
    assert decided["call_id"] == outcome.call_id and decided["decision"] == "approved"
    assert decided["decided_by"] == "ScriptedApprover"
    call = [r for r in logger.records if r["event"] == "tool.call"][-1]
    assert call["approval_id"] == outcome.approval_id
    assert call["idempotency_key"] == "publish-1"


def test_specs_expose_schema_and_policy_for_function_calling(toolkit_factory):
    specs = toolkit_factory().specs()
    assert set(specs) == {"search_docs", "get_room", "estimate_budget", "create_event_draft", "publish_event"}
    assert specs["publish_event"]["requires_approval"] is True
    assert specs["publish_event"]["parameters"]["type"] == "object"


def test_replayed_outcome_keeps_the_original_approval_id(toolkit_factory):
    toolkit = toolkit_factory(decisions=["approved"])
    toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="draft-1")
    first = toolkit.call("publish_event", {"event_id": EVENT}, idempotency_key="publish-1")
    replay = toolkit.call("publish_event", {"event_id": EVENT}, idempotency_key="publish-1")
    assert replay.status == "replayed"
    assert replay.approval_id == first.approval_id
    assert replay.result == first.result
