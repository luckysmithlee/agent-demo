"""用 Agents SDK 的工具循环、生命周期钩子和 RunState 编排技术调研。"""

import asyncio
import json

from agents import Agent, ModelResponse, RunConfig, RunHooks, Runner, RunState, Usage, function_tool
from agents.models.interface import Model
from openai.types.responses import ResponseFunctionToolCall

from research_shared import Report, ResearchContext, search_query


class _ResearchModel(Model):
    """固定两次工具选择，便于与图版本使用同一次搜索和同一套归纳逻辑。"""

    def __init__(self, topic: str) -> None:
        self.topic = topic

    async def get_response(self, *, input, **kwargs) -> ModelResponse:
        """从 SDK 消息历史读取检索结果，安排下一次工具调用。"""
        items = input if isinstance(input, list) else []
        search_output = next(
            (
                item["output"]
                for item in items
                if item.get("type") == "function_call_output" and item["call_id"] == "call_search_sources"
            ),
            None,
        )
        if search_output is None:
            name, arguments = "search_sources", {"query": search_query(self.topic)}
        else:
            name = "synthesize_report"
            arguments = {"topic": self.topic, "evidence_json": search_output}
        call = ResponseFunctionToolCall(
            type="function_call", name=name, call_id=f"call_{name}",
            arguments=json.dumps(arguments, ensure_ascii=False),
        )
        return ModelResponse(output=[call], usage=Usage(), response_id=None)

    def stream_response(self, *args, **kwargs):
        raise NotImplementedError("本练习使用 Runner.run 收集结果。")


class _ToolTrace(RunHooks):
    """从 SDK 的工具生命周期记录真实执行顺序。"""

    def __init__(self, research: ResearchContext) -> None:
        self.research = research

    async def on_tool_start(self, context, agent, tool) -> None:
        self.research.observe("tool_start", tool=tool.name, call_id=context.tool_call_id)


def run(topic: str, context: ResearchContext, *, pause: bool = False) -> Report:
    """执行调研，启用暂停时在归纳前序列化并重新加载 RunState。"""

    @function_tool(failure_error_function=None)
    def search_sources(query: str) -> str:
        """搜索技术资料，返回带来源编号的 JSON 证据。"""
        return json.dumps(context.search(query), ensure_ascii=False)

    @function_tool(needs_approval=pause, failure_error_function=None)
    def synthesize_report(topic: str, evidence_json: str) -> str:
        """根据搜索工具返回的证据生成带引用的三条结论。"""
        return context.synthesize(topic, json.loads(evidence_json)).model_dump_json()

    agent = Agent(
        name="Technical Research",
        model=_ResearchModel(topic),
        tools=[search_sources, synthesize_report],
        tool_use_behavior={"stop_at_tool_names": [synthesize_report.name]},
    )
    config = RunConfig(tracing_disabled=True)
    hooks = _ToolTrace(context)

    async def execute() -> Report:
        result = await Runner.run(agent, topic, hooks=hooks, run_config=config, max_turns=2)
        if result.interruptions:
            context.observe(
                "run_state", items=[item.type for item in result.new_items],
                pending=[item.name for item in result.interruptions],
            )
            serialized = result.to_state().to_string()
            context.observe("paused", tool=synthesize_report.name)
            context.confirm()
            state = await RunState.from_string(agent, serialized)
            for pending in state.get_interruptions():
                state.approve(pending)
            context.observe("resumed", tool=synthesize_report.name)
            result = await Runner.run(agent, state, hooks=hooks, run_config=config)
        context.observe(
            "run_state", items=[item.type for item in result.new_items],
            pending=[item.name for item in result.interruptions],
        )
        return Report.model_validate_json(result.final_output)

    return asyncio.run(execute())
