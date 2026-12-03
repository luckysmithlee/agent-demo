"""用固定模型响应验证真实 Harness 工具和会话状态。"""

import asyncio
import json

import pytest
from agent_framework import ChatResponse, Content, Message
from agent_framework.openai import OpenAIChatClient

from microsoft_agent_framework_practice import AGENT_INSTRUCTIONS, HARNESS_INSTRUCTIONS, run_research


@pytest.mark.parametrize("answer", ["", "y"])
def test_research_resumes_only_after_confirmation(monkeypatch, tmp_path, capsys, answer):
    model_inputs = []
    replies = [
        [
            Content.from_function_call(
                "todo", "todos_add", arguments={"todos": [{"title": "核对官方资料"}]}
            ),
            Content.from_function_call(
                "write", "file_memory_write",
                arguments={"file_name": "plan.md", "content": "先读 Workflows，再读 Agent Harness。"},
            ),
        ],
        ["研究计划已就绪"],
    ]
    if answer == "y":
        replies += [
            [
                Content.from_function_call("pending", "todos_get_remaining"),
                Content.from_function_call("read", "file_memory_read", arguments={"file_name": "plan.md"}),
                Content.from_function_call("source", "read_reference", arguments={"topic": "workflows"}),
            ],
            ["简报已完成"],
        ]

    async def respond(self, *, messages, options, **kwargs):
        model_inputs.append((list(messages), dict(options)))
        return ChatResponse(messages=Message("assistant", replies.pop(0)))

    monkeypatch.setattr(OpenAIChatClient, "_inner_get_response", respond)
    monkeypatch.setattr("builtins.input", lambda _: answer)
    asyncio.run(run_research(OpenAIChatClient(model="test-model", api_key="test-key"), tmp_path))

    assert not replies
    output = capsys.readouterr().out
    assert "研究计划已就绪" in output
    _, plan_options = model_inputs[0]
    planning_instructions = plan_options["instructions"]
    assert planning_instructions.index(HARNESS_INSTRUCTIONS.strip()) < planning_instructions.index(AGENT_INSTRUCTIONS)
    assert "currently operating in the plan mode" in planning_instructions.lower()
    assert all(tool.name != "mode_set" for tool in plan_options["tools"])
    if answer == "y":
        assert "简报已完成" in output
        execute_messages, execute_options = model_inputs[2]
        assert "研究计划已就绪" in [message.text for message in execute_messages]
        assert "currently operating in the execute mode" in execute_options["instructions"].lower()
        results = {
            content.call_id: str(content.result)
            for message in model_inputs[3][0]
            for content in message.contents
            if content.type == "function_result"
        }
        assert json.loads(results["pending"])[0]["title"] == "核对官方资料"
        assert "先读 Workflows，再读 Agent Harness。" in results["read"]
        assert "learn.microsoft.com" in results["source"]
