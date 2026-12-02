"""协会 MCP 适配层：注册角色允许的工具、资源模板和审核提示词。"""

import os
from typing import Annotated, Literal, cast

from association_toolkit import ToolOutcome
from association_toolkit.data import DOCS
from association_toolkit.schemas import EventId, RoomId, ShortText
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ResourceNotFoundError
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import AwareDatetime, Field

from club_service import ClubService

Role = Literal["reader", "organizer", "publisher"]
Attendees = Annotated[int, Field(ge=1, le=2000)]
Hours = Annotated[float, Field(gt=0, le=24, multiple_of=0.5)]
DraftKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,121}$")]
ClubToolResult = Annotated[CallToolResult, ToolOutcome]

_DOCS_BY_ID = {doc.doc_id: doc.body for doc in DOCS}
_RULES = {"publish": "doc-01", "room": "doc-02", "budget": "doc-03"}
_TEMPLATES = {"event-notice": "doc-04"}


def _document(index: dict[str, str], name: str) -> str:
    doc_id = index.get(name)
    if doc_id is None:
        raise ResourceNotFoundError("该协会资料不存在。")
    return _DOCS_BY_ID[doc_id]


def _tool_result(outcome: ToolOutcome) -> ClubToolResult:
    """保留结构化状态，同时提供文本内容给只读内容块的客户端。"""
    return CallToolResult(
        content=[TextContent(type="text", text=outcome.model_dump_json())],
        structured_content=outcome.model_dump(mode="json"),
        is_error=outcome.status in {"invalid", "error", "rejected"},
    )


def create_server(service: ClubService | None = None, *, role: Role = "reader") -> MCPServer:
    """按宿主传入的固定角色创建服务，工具发现与调用共用同一注册表。"""
    if role not in {"reader", "organizer", "publisher"}:
        raise ValueError(f"未知的协会角色：{role}")
    service = service if service is not None else ClubService()
    server = MCPServer("Club Association")
    read_only = ToolAnnotations(read_only_hint=True, open_world_hint=False)
    local_write = ToolAnnotations(
        read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False,
    )

    @server.tool(annotations=read_only)
    async def search_club_docs(query: ShortText) -> ClubToolResult:
        """搜索协会样例文档，返回命中的标题、摘要和出处编号。"""
        return _tool_result(await service.call("search_docs", {"query": query}))

    @server.tool(annotations=read_only)
    async def get_room_status(room_id: RoomId) -> ClubToolResult:
        """读取会议室样例登记信息，包括容量、费率和可用标记。"""
        return _tool_result(await service.call("get_room", {"room_id": room_id}))

    @server.tool(annotations=read_only)
    async def estimate_budget(attendees: Attendees, hours: Hours) -> ClubToolResult:
        """估算指定人数和时长的预算，金额以元计。"""
        args = {"attendees": attendees, "duration_hours": hours}
        return _tool_result(await service.call("estimate_budget", args))

    if role in {"organizer", "publisher"}:
        @server.tool(annotations=local_write)
        async def create_event_draft(
            title: ShortText, room_id: RoomId, start_at: AwareDatetime,
            hours: Hours, attendees: Attendees, idempotency_key: DraftKey,
        ) -> ClubToolResult:
            """保存内部草案。开始时间须带时区，重试应传入相同幂等键。"""
            args = {
                "title": title, "room_id": room_id, "start_at": start_at,
                "duration_hours": hours, "attendees": attendees,
            }
            return _tool_result(await service.call("create_event_draft", args, idempotency_key=idempotency_key))

    if role == "publisher":
        @server.tool(annotations=local_write)
        async def publish_event(event_id: EventId) -> ClubToolResult:
            """为指定活动申请发布审批，批准后更新本地活动状态。"""
            return _tool_result(await service.call("publish_event", {"event_id": event_id}))

    @server.resource("club://rules/{name}", mime_type="text/plain")
    def rule(name: str) -> str:
        """按名称读取预算、会议室或发布规则。"""
        return _document(_RULES, name)

    @server.resource("club://templates/{name}", mime_type="text/plain")
    def template(name: str) -> str:
        """按名称读取活动通知模板。"""
        return _document(_TEMPLATES, name)

    @server.prompt()
    def event_review(event_id: EventId) -> str:
        """生成供客户端使用的草案审核清单。"""
        return (
            f"请审核活动草案 {event_id}。请核对活动时间、场地容量、预算和通知必填项，"
            "列出缺失证据和需要人工确认的事项。遵循协会发布审批流程。"
        )

    return server


# 角色由启动进程的宿主设置，工具参数和请求元数据都不参与角色选择。
mcp = create_server(role=cast(Role, os.getenv("CLUB_MCP_ROLE", "reader")))


if __name__ == "__main__":
    mcp.run()
