"""离线验证 SDK 将首轮对话历史传给下一轮模型调用。"""

import asyncio
from functools import partial
from unittest.mock import Mock

from agents import Agent, ModelResponse, Usage, trace
from agents.models.interface import Model
from openai.types.responses import ResponseOutputMessage, ResponseOutputText

import agent_session


def test_second_turn_receives_session_history(monkeypatch):
    model = Mock(spec=Model)
    reply = "你正在准备 Agent 入门分享会。"
    model.get_response.return_value = ModelResponse(
        output=[
            ResponseOutputMessage(
                id="msg_test",
                type="message",
                role="assistant",
                status="completed",
                content=[ResponseOutputText(text=reply, type="output_text", annotations=[])],
            )
        ],
        usage=Usage(),
        response_id=None,
    )
    monkeypatch.setattr(agent_session, "Agent", partial(Agent, model=model))

    with trace("Session 离线测试", disabled=True):
        asyncio.run(agent_session.main())

    first, second = [call.kwargs["input"] for call in model.get_response.await_args_list]
    assert first == [{"content": "我正在准备 Agent 入门分享会。", "role": "user"}]
    assert [item["role"] for item in second] == ["user", "assistant", "user"]
    assert second[0] == first[0]
    assert second[1]["content"][0]["text"] == reply
    assert second[2]["content"] == "我刚才说我要准备什么？"
