"""离线检查 SDK 工具入口和强制调用配置。"""

import asyncio
import json

from agents.tool_context import ToolContext

from venue_tool import agent, get_room_status


def invoke(room_id: str) -> str:
    """通过 SDK 的工具入口执行查询，验证参数解析和返回值。"""
    return asyncio.run(get_room_status.on_invoke_tool(
        ToolContext(context=None, tool_name="get_room_status", tool_call_id="test",
                    tool_arguments=json.dumps({"room_id": room_id})),
        json.dumps({"room_id": room_id})
    ))


def test_room_lookup():
    assert invoke(" a201 ") == "room=A201, capacity=120, available=True"
    assert invoke("b105") == "room=B105, capacity=60, available=False"
    assert invoke("unknown") == "Room UNKNOWN not found"


def test_agent_requires_tool():
    assert agent.tools == [get_room_status]
    assert agent.model_settings.tool_choice == "required"
