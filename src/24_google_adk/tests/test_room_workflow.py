"""通过 ADK Runner 验证会议室工作流的实际路由和输出。"""

import asyncio

import pytest
from google.adk.runners import InMemoryRunner

from room_workflow.agent import root_agent


@pytest.mark.parametrize(
    ("room_id", "expected", "message"),
    [
        (
            " a201 ",
            {"status": "success", "room_id": "A201", "available": True, "decision": "candidate"},
            "A201 在示例数据中可用，列为候选。",
        ),
        (
            "B105",
            {"status": "success", "room_id": "B105", "available": False, "decision": "skip"},
            "B105 在示例数据中不可用，跳过。",
        ),
        (
            "Z999",
            {"status": "not_found", "room_id": "Z999", "decision": "skip"},
            "Z999 未收录于示例数据，跳过。",
        ),
    ],
)
def test_routes_room_lookup(room_id, expected, message):
    """同时验证路由信号、末端结构化输出和用户消息。"""
    runner = InMemoryRunner(agent=root_agent)
    lookup, result = asyncio.run(runner.run_debug(room_id, quiet=True))

    assert lookup.actions.route == expected["decision"]
    assert result.output == expected
    assert [part.text for part in result.content.parts] == [message]
