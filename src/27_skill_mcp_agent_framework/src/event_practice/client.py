"""让宿主通过真实 stdio 连接读取 MCP 结构化结果。"""

import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from association_toolkit import ToolOutcome
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters
from mcp.shared.exceptions import MCPError
from mcp.types import REQUEST_TIMEOUT
from pydantic import ValidationError


class MCPToolClient:
    """将协议超时和工具错误交给框架作为观察，便于安全停止。"""

    def __init__(self, client: Client) -> None:
        self.client = client

    async def call(self, name: str, args: dict) -> dict:
        try:
            result = await self.client.call_tool(name, args)
        except MCPError as exc:
            if exc.code == REQUEST_TIMEOUT:
                return {"status": "error", "error": {"code": "timeout", "message": "MCP 调用超时。"}}
            return {"status": "error", "error": {"code": "mcp_error", "message": str(exc)}}
        try:
            outcome = ToolOutcome.model_validate(result.structured_content)
        except ValidationError:
            outcome = None
        if outcome is None or outcome.tool != name or (result.is_error and outcome.status in {"ok", "replayed"}):
            return {"status": "error", "error": {"code": "invalid_result", "message": "MCP 返回了无效的工具结果。"}}
        return outcome.model_dump(mode="json")


@asynccontextmanager
async def connect_tools(*, save_draft: bool) -> AsyncIterator[MCPToolClient]:
    """通过宿主进程选择角色，检查服务实际暴露的工具集合。"""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "event_practice.server"],
        env={"EVENT_MCP_ROLE": "organizer" if save_draft else "reader"},
    )
    async with Client(params, read_timeout_seconds=5.0) as client:
        expected = {"search_rules", "get_room_status", "estimate_budget"}
        if save_draft:
            expected.add("create_event_draft")
        if {tool.name for tool in (await client.list_tools()).tools} != expected:
            raise RuntimeError("MCP 工具清单与当前运行角色不一致。")
        yield MCPToolClient(client)
