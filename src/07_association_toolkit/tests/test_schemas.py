"""参数模型边界：清洗、拒绝多余字段、时区与取值约束、JSON Schema 输出。"""

import pytest
from pydantic import ValidationError

from association_toolkit import (
    CreateEventDraftArgs,
    EstimateBudgetArgs,
    GetRoomArgs,
    PublishEventArgs,
    SearchDocsArgs,
    build_tools,
)
from association_toolkit.storage import MemoryStore


def error_codes(exc: ValidationError) -> dict[str, str]:
    """把校验错误压成 {字段路径: 错误类型}，便于精确断言是哪一项不满足。"""
    return {".".join(str(part) for part in error["loc"]): error["type"] for error in exc.errors()}


def test_room_id_is_stripped_and_uppercased_before_pattern_check():
    assert GetRoomArgs.model_validate({"room_id": " a201 "}).room_id == "A201"


@pytest.mark.parametrize("room_id", ["a20", "A20", "A2010", "201"])
def test_room_id_must_match_letter_plus_three_digits(room_id):
    with pytest.raises(ValidationError) as excinfo:
        GetRoomArgs.model_validate({"room_id": room_id})
    assert error_codes(excinfo.value) == {"room_id": "string_pattern_mismatch"}


def test_unknown_fields_are_rejected_instead_of_silently_dropped():
    with pytest.raises(ValidationError) as excinfo:
        GetRoomArgs.model_validate({"room_id": "A201", "capacity": 999})
    assert error_codes(excinfo.value) == {"capacity": "extra_forbidden"}


def test_blank_query_fails_after_whitespace_is_stripped():
    with pytest.raises(ValidationError) as excinfo:
        SearchDocsArgs.model_validate({"query": "   "})
    assert error_codes(excinfo.value) == {"query": "string_too_short"}


def test_search_limit_is_bounded():
    with pytest.raises(ValidationError):
        SearchDocsArgs.model_validate({"query": "审批", "limit": 0})
    with pytest.raises(ValidationError):
        SearchDocsArgs.model_validate({"query": "审批", "limit": 21})
    assert SearchDocsArgs.model_validate({"query": "审批"}).limit == 5


def test_duration_must_be_a_multiple_of_half_an_hour():
    with pytest.raises(ValidationError) as excinfo:
        EstimateBudgetArgs.model_validate({"attendees": 10, "duration_hours": 1.3})
    assert error_codes(excinfo.value) == {"duration_hours": "multiple_of"}
    assert EstimateBudgetArgs.model_validate({"attendees": 10, "duration_hours": 2.5}).room_id is None


@pytest.mark.parametrize(
    "field, value, expected",
    [
        ("attendees", 0, "greater_than_equal"),
        ("attendees", 2001, "less_than_equal"),
        ("duration_hours", 0, "greater_than"),
        ("duration_hours", 25, "less_than_equal"),
    ],
)
def test_estimate_budget_bounds(field, value, expected):
    with pytest.raises(ValidationError) as excinfo:
        EstimateBudgetArgs.model_validate({"attendees": 10, "duration_hours": 1, field: value})
    assert error_codes(excinfo.value) == {field: expected}


def test_start_at_must_carry_a_timezone():
    naive = {**_draft_args(), "start_at": "2026-12-19T14:00:00"}
    with pytest.raises(ValidationError) as excinfo:
        CreateEventDraftArgs.model_validate(naive)
    assert error_codes(excinfo.value) == {"start_at": "timezone_aware"}

    aware = CreateEventDraftArgs.model_validate(_draft_args())
    assert aware.start_at.utcoffset().total_seconds() == 8 * 3600


def test_event_id_pattern_rejects_arbitrary_strings():
    assert PublishEventArgs.model_validate({"event_id": "evt_0123456789ab"}).event_id
    with pytest.raises(ValidationError):
        PublishEventArgs.model_validate({"event_id": "evt_0123456789abc"})
    with pytest.raises(ValidationError):
        PublishEventArgs.model_validate({"event_id": "../etc/passwd"})


def test_every_tool_exposes_a_json_schema_with_its_required_fields():
    tools = build_tools(drafts=MemoryStore())
    parameters = tools["create_event_draft"].spec()["parameters"]
    assert set(parameters["required"]) == {"title", "room_id", "start_at", "duration_hours", "attendees"}
    assert parameters["properties"]["room_id"]["pattern"] == "^[A-Z]\\d{3}$"
    assert tools["search_docs"].spec()["parameters"]["properties"]["limit"]["default"] == 5


def _draft_args() -> dict:
    return {
        "title": "测试活动",
        "room_id": "A201",
        "start_at": "2026-12-19T14:00:00+08:00",
        "duration_hours": 2,
        "attendees": 10,
    }
