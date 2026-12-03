"""为两套框架共用活动输入、证据校验和写入回执。"""

import re
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Protocol, TypeVar

from association_toolkit.schemas import (
    ArgsModel, CreateEventDraftResult, EstimateBudgetResult, EventId, GetRoomResult, SearchDocsResult,
)
from pydantic import AwareDatetime, BaseModel, ValidationError

from .server import Attendees, DraftKey, Hours, RoomId, ShortText

Confirm = Callable[[dict], bool]
Trace = Callable[[str, dict], None]
Result = TypeVar("Result", bound=BaseModel)


class ToolClient(Protocol):
    """框架消费已解包的 MCP 工具结果，传输由宿主提供。"""

    async def call(self, name: str, args: dict) -> dict: ...


class EventRequest(ArgsModel):
    """宿主整理并校验的活动参数；save_draft 只表示愿意发起审批。"""

    title: ShortText
    attendees: Attendees
    hours: Hours
    room_id: RoomId
    start_at: AwareDatetime
    idempotency_key: DraftKey
    save_draft: bool = False


class DraftReceipt(CreateEventDraftResult):
    """回执的活动编号须符合工具包定义的格式。"""

    event_id: EventId


def read_calls(request: EventRequest) -> dict[str, dict]:
    """查询规则、场地和同一场地的预算，顺序用于离线对照。"""
    return {
        "search_rules": {"query": "审批 会议室 预算"},
        "get_room_status": {"room_id": request.room_id},
        "estimate_budget": {"attendees": request.attendees, "hours": request.hours, "room_id": request.room_id},
    }


def draft_args(request: EventRequest) -> dict:
    """序列化从审批到 MCP 执行都要使用的同一份草案参数。"""
    return request.model_dump(mode="json", exclude={"save_draft"})


def read_result(outcome: dict, schema: type[Result]) -> Result | None:
    """从成功且未截断的工具回执中读取符合预期结构的结果。"""
    if outcome.get("status") in {"ok", "replayed"} and outcome.get("result_truncated") is False:
        try:
            return schema.model_validate(outcome["result"])
        except (KeyError, ValidationError):
            return None
    return None


def _problem(tool: str, outcome: dict) -> str:
    if outcome.get("result_truncated"):
        return f"{tool} 的证据被截断，请缩小查询范围后重试。"
    error = outcome.get("error") or {}
    return f"{tool}：{error.get('message') or '缺少可验证的工具结果。'}"


def _budget_cap(rules: SearchDocsResult) -> int | None:
    # shortcut: 预算上限从固定样例措辞读取，接入可变规则库时使用结构化政策字段。
    text = next((hit.snippet for hit in rules.hits if hit.doc_id == "doc-03"), "")
    match = re.search(r"预算上限默认\s*([0-9]+)\s*元", text)
    return int(match[1]) if match else None


def check_evidence(request: EventRequest, evidence: dict[str, dict]) -> list[str]:
    """证据缺失、截断或与方案不一致时，返回拦截写入的原因。"""
    problems = []
    rules = read_result(evidence.get("search_rules", {}), SearchDocsResult)
    room = read_result(evidence.get("get_room_status", {}), GetRoomResult)
    budget = read_result(evidence.get("estimate_budget", {}), EstimateBudgetResult)
    if rules is None:
        problems.append(_problem("search_rules", evidence.get("search_rules", {})))
    elif not {"doc-01", "doc-02", "doc-03"}.issubset(hit.doc_id for hit in rules.hits):
        problems.append("审批、场地和预算的规则证据未齐备。")
    elif (cap := _budget_cap(rules)) is None:
        problems.append("无法从预算规则 doc-03 确认上限。")
    elif budget and budget.total_yuan > cap:
        problems.append(f"估算超过 doc-03 的 {cap} 元上限，超额预算须单独审批。")
    if room is None:
        problems.append(_problem("get_room_status", evidence.get("get_room_status", {})))
    elif room.room.room_id != request.room_id or not room.room.available or room.room.capacity < request.attendees:
        problems.append("候选场地编号、登记状态或容量不满足方案要求。")
    if budget is None:
        problems.append(_problem("estimate_budget", evidence.get("estimate_budget", {})))
    elif (budget.room_id, budget.attendees, budget.duration_hours) != (request.room_id, request.attendees, request.hours):
        problems.append("预算估算的场地、人数或时长与方案不一致。")
    if request.start_at <= datetime.now(timezone.utc):
        problems.append("活动开始时间须晚于当前时间。")
    return problems


def make_report(
    request: EventRequest, evidence: dict[str, dict], *, draft: dict | None = None, rejected: bool = False,
) -> dict:
    """汇总证据并核对 MCP 回执，只有可验证的回执才标为已保存。"""
    problems = check_evidence(request, evidence)
    status = "blocked" if problems else "preview"
    if rejected:
        status = "rejected"
    if draft is not None:
        receipt = read_result(draft, DraftReceipt)
        budget = read_result(evidence.get("estimate_budget", {}), EstimateBudgetResult)
        status = "error"
        if receipt is None:
            problems.append(_problem("create_event_draft", draft))
        elif not (
            budget
            and receipt.estimated_total_yuan == budget.total_yuan
            and (receipt.title, receipt.room_id, receipt.start_at, receipt.duration_hours, receipt.attendees)
            == (request.title, request.room_id, request.start_at, request.hours, request.attendees)
        ):
            problems.append("草案回执与获批方案或预算不一致，须人工核对。")
        else:
            status = "saved"
    return {
        "status": status,
        "request": request.model_dump(mode="json"),
        "evidence": evidence,
        "draft": draft,
        "problems": problems,
    }
