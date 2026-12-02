"""用固定模型响应验证 Runner 中的工具执行和控制权流转。"""

import json
from unittest.mock import Mock

import pytest
from agents import ModelResponse, RunConfig, Runner, Usage
from agents.models.interface import Model
from openai.types.responses import (
    ResponseFunctionToolCall,
    ResponseOutputMessage,
    ResponseOutputText,
)

from agents_sdk_practice import build_demos


RULE = "公开发布前需要负责人批准。"


def tool_call(name, **arguments):
    return ResponseFunctionToolCall(
        type="function_call",
        name=name,
        call_id=f"call_{name}",
        arguments=json.dumps(arguments),
    )


def reply(text):
    return ResponseOutputMessage(
        id="msg_test",
        type="message",
        role="assistant",
        status="completed",
        content=[ResponseOutputText(type="output_text", text=text, annotations=[])],
    )


def run_demo(mode, *items):
    """替换模型响应，让真实 Runner 执行工具和 Handoff。"""
    agent, prompt = build_demos()[mode]
    model = Mock(spec=Model)
    model.get_response.side_effect = [
        ModelResponse(output=[item], usage=Usage(), response_id=None) for item in items
    ]
    result = Runner.run_sync(
        agent, prompt, run_config=RunConfig(model=model, tracing_disabled=True)
    )
    calls = [call.kwargs for call in model.get_response.await_args_list]
    return result, calls


def test_basic_agent_returns_final_output():
    result, calls = run_demo("basic", reply("Agent 会按指令执行任务。"))

    assert result.last_agent.name == "Association Assistant"
    assert result.final_output == "Agent 会按指令执行任务。"
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("topic", "expected"),
    [("publish", RULE), ("budget", "预算超出上限需要二次审批。"), ("unknown", "No rule found.")],
)
def test_function_tool_returns_rule_to_event_assistant(topic, expected):
    result, calls = run_demo("tool", tool_call("get_event_rule", topic=topic), reply(expected))

    assert calls[1]["input"][-1]["output"] == expected
    assert result.last_agent.name == "Event Assistant"
    assert result.final_output == expected


def test_manager_receives_research_output_and_answers():
    research_output = f"查到发布规则。{RULE}"
    manager_output = f"协会的要求是：{RULE}"
    result, calls = run_demo(
        "manager",
        tool_call("research_event_rule", input="查询发布规则"),
        tool_call("get_event_rule", topic="publish"),
        reply(research_output),
        reply(manager_output),
    )

    assert calls[2]["input"][-1]["output"] == RULE
    assert calls[3]["input"][-1]["output"] == research_output
    assert result.last_agent.name == "Manager"
    assert result.final_output == manager_output


def test_handoff_transfers_control_to_research_agent():
    result, calls = run_demo(
        "handoff",
        tool_call("transfer_to_research_agent"),
        tool_call("get_event_rule", topic="publish"),
        reply(RULE),
    )

    assert calls[2]["input"][-1]["output"] == RULE
    handoff = next(item for item in result.new_items if item.type == "handoff_output_item")
    assert handoff.source_agent.name == "Triage Agent"
    assert handoff.target_agent is result.last_agent
    assert result.last_agent.name == "Research Agent"
    assert result.final_output == RULE
