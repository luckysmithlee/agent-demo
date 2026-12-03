"""为活动策划实战提供角色受限的 stdio MCP 服务。"""

import os
from typing import Annotated, Literal, cast

from association_toolkit import ToolOutcome, limit_result
from association_toolkit.data import DOCS
from association_toolkit.schemas import RoomId, ShortText
from association_toolkit.toolkit import DEFAULT_MAX_RESULT_CHARS
from club_service import ClubService
from mcp.server import MCPServer
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import AwareDatetime, Field

Role = Literal["reader", "organizer"]
Attendees = Annotated[int, Field(ge=1, le=2000)]
Hours = Annotated[float, Field(gt=0, le=24, multiple_of=0.5)]
DraftKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,121}$")]
EventToolResult = Annotated[CallToolResult, ToolOutcome]
_RULE_TEXTS = {doc.doc_id: doc.body for doc in DOCS}


def _tool_result(name: str, outcome: ToolOutcome) -> EventToolResult:
    """保留工具包的状态、截断标记和错误类型，统一使用 MCP 工具名。"""
    result = outcome.model_copy(update={"tool": name})
    return CallToolResult(
        content=[TextContent(type="text", text=result.model_dump_json())],
        structured_content=result.model_dump(mode="json"),
        is_error=result.status in {"invalid", "error", "rejected"},
    )


def create_server(service: ClubService | None = None, *, role: Role = "reader") -> MCPServer:
    """由可信宿主指定进程角色，工具注册表同时约束发现和调用。"""
    if role not in {"reader", "organizer"}:
        raise ValueError(f"未知的活动策划角色：{role}")
    service = service if service is not None else ClubService()
    server = MCPServer("Event Planning Practice")
    read_only = ToolAnnotations(read_only_hint=True, open_world_hint=False)

    @server.tool(annotations=read_only)
    async def search_rules(query: ShortText) -> EventToolResult:
        """检索协会样例资料，返回匹配的规则标题、文档编号和文本。"""
        outcome = await service.call("search_docs", {"query": query})
        if outcome.status == "ok" and not outcome.result_truncated and outcome.result is not None:
            # 工具包的短摘要可能省去预算上限，补全样例规则后再次限制结果尺寸。
            hits = [{**hit, "snippet": _RULE_TEXTS.get(hit["doc_id"], hit["snippet"])} for hit in outcome.result["hits"]]
            result, truncated = limit_result({**outcome.result, "hits": hits}, DEFAULT_MAX_RESULT_CHARS)
            outcome = outcome.model_copy(update={"result": result, "result_truncated": truncated})
        return _tool_result("search_rules", outcome)

    @server.tool(annotations=read_only)
    async def get_room_status(room_id: RoomId) -> EventToolResult:
        """读取样例场地的容量、设备、费率和可用标记。"""
        return _tool_result("get_room_status", await service.call("get_room", {"room_id": room_id}))

    @server.tool(annotations=read_only)
    async def estimate_budget(
        attendees: Attendees, hours: Hours, room_id: RoomId | None = None,
    ) -> EventToolResult:
        """估算金额（元）。提供房间编号时按其费率计价，否则使用样例标准费率。"""
        if room_id is not None:
            # 工具包的估价处理器按房间编号取费率，先验证编号可返回明确的业务错误。
            room = await service.call("get_room", {"room_id": room_id})
            if room.status != "ok":
                return _tool_result("estimate_budget", room)
        args = {"attendees": attendees, "duration_hours": hours, "room_id": room_id}
        return _tool_result("estimate_budget", await service.call("estimate_budget", args))

    if role == "organizer":
        @server.tool(annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False,
        ))
        async def create_event_draft(
            title: ShortText, room_id: RoomId, start_at: AwareDatetime,
            hours: Hours, attendees: Attendees, idempotency_key: DraftKey,
        ) -> EventToolResult:
            """供宿主获批后保存本地草案。开始时间须带时区，重试沿用原幂等键。"""
            args = {
                "title": title, "room_id": room_id, "start_at": start_at,
                "duration_hours": hours, "attendees": attendees,
            }
            outcome = await service.call("create_event_draft", args, idempotency_key=idempotency_key)
            return _tool_result("create_event_draft", outcome)

    return server


if __name__ == "__main__":
    create_server(role=cast(Role, os.getenv("EVENT_MCP_ROLE", "reader"))).run()
