"""通过 SDK 工具循环执行 MCP 调用，并用 RunState 保存待审批的写操作。"""

import json

from agents import Agent, ModelResponse, RunConfig, RunHooks, Runner, RunState, Usage, function_tool
from agents.models.interface import Model
from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage, ResponseOutputText

from .workflow import Confirm, EventRequest, ToolClient, Trace, check_evidence, draft_args, make_report, read_calls


def _tool_outputs(items: str | list) -> dict[str, str]:
    """使用工具调用 ID 把 SDK 消息历史中的结果关联到本次计划。"""
    return {
        item["call_id"].removeprefix("call_"): item["output"]
        for item in (items if isinstance(items, list) else [])
        if item.get("type") == "function_call_output"
    }


def _read_evidence(outputs: dict[str, str], calls: dict[str, dict]) -> dict[str, dict]:
    return {name: json.loads(outputs[name]) for name in calls if name in outputs}


class _PlanningModel(Model):
    """按 SDK 提供的工具历史作决定，使两版在无密钥环境下可重复比较。"""

    def __init__(self, request: EventRequest) -> None:
        self.request = request
        self.calls = read_calls(request)

    async def get_response(self, *, input, **kwargs) -> ModelResponse:
        outputs = _tool_outputs(input)
        call = next(((name, args) for name, args in self.calls.items() if name not in outputs), None)
        if (
            call is None
            and self.request.save_draft
            and "create_event_draft" not in outputs
            and not check_evidence(self.request, _read_evidence(outputs, self.calls))
        ):
            call = ("create_event_draft", draft_args(self.request))
        item: ResponseOutputMessage | ResponseFunctionToolCall
        if call is None:
            item = ResponseOutputMessage(
                id="plan_complete", type="message", role="assistant", status="completed",
                content=[ResponseOutputText(type="output_text", text="活动策划流程已完成。", annotations=[])],
            )
        else:
            name, args = call
            item = ResponseFunctionToolCall(
                type="function_call", name=name, call_id=f"call_{name}",
                arguments=json.dumps(args, ensure_ascii=False),
            )
        return ModelResponse(output=[item], usage=Usage(), response_id=None)

    def stream_response(self, *args, **kwargs):
        raise NotImplementedError("本练习使用 Runner.run 收集工具结果。")


class _ToolTrace(RunHooks):
    """只记录真正开始执行的工具，便于看出审批是否拦住了写入。"""

    def __init__(self, trace: Trace) -> None:
        self.trace = trace

    async def on_tool_start(self, context, agent, tool) -> None:
        self.trace("sdk_tool_start", {"tool": tool.name, "call_id": context.tool_call_id})


async def run(
    request: EventRequest,
    client: ToolClient,
    *,
    instructions: str,
    confirm: Confirm,
    trace: Trace,
) -> dict:
    """查询证据，按需停在写工具审批点，随后从 SDK 状态恢复并核对回执。"""

    async def call_mcp(name: str, args: dict) -> str:
        return json.dumps(await client.call(name, args), ensure_ascii=False)

    @function_tool(failure_error_function=None)
    async def search_rules(query: str) -> str:
        """查找协会活动规则，返回匹配的证据。"""
        return await call_mcp("search_rules", {"query": query})

    @function_tool(failure_error_function=None)
    async def get_room_status(room_id: str) -> str:
        """查询会议室当前登记的容量、费率与可用标记。"""
        return await call_mcp("get_room_status", {"room_id": room_id})

    @function_tool(failure_error_function=None)
    async def estimate_budget(attendees: int, hours: float, room_id: str) -> str:
        """按人数、时长和候选会议室估算预算。"""
        return await call_mcp("estimate_budget", {"attendees": attendees, "hours": hours, "room_id": room_id})

    @function_tool(needs_approval=True, failure_error_function=None)
    async def create_event_draft(
        title: str, room_id: str, start_at: str, hours: float, attendees: int, idempotency_key: str,
    ) -> str:
        """保存人工确认的活动草案，重试沿用相同幂等键。"""
        args = {
            "title": title, "room_id": room_id, "start_at": start_at,
            "hours": hours, "attendees": attendees, "idempotency_key": idempotency_key,
        }
        return await call_mcp("create_event_draft", args)

    tools = [search_rules, get_room_status, estimate_budget]
    if request.save_draft:
        tools.append(create_event_draft)
    model = _PlanningModel(request)
    agent = Agent(name="协会活动策划", model=model, instructions=instructions, tools=tools)
    config = RunConfig(tracing_disabled=True)
    hooks = _ToolTrace(trace)
    result = await Runner.run(agent, request.title, hooks=hooks, run_config=config, max_turns=6)
    evidence = _read_evidence(_tool_outputs(result.to_input_list()), model.calls)
    preview = make_report(request, evidence)
    if not result.interruptions:
        return preview

    # shortcut: 快照字符串留在内存，需要跨进程恢复时保存到受信任的存储。
    serialized = result.to_state().to_string()
    state = await RunState.from_string(agent, serialized)
    (pending,) = state.get_interruptions()
    approved_args = draft_args(request)
    if (
        pending.name != "create_event_draft"
        or json.loads(pending.raw_item.arguments) != approved_args
        or check_evidence(request, evidence)
    ):
        raise RuntimeError("待审批的写操作与计划不一致。")

    trace("approval_required", {"tool": pending.name})
    approved = confirm({**preview, "draft_args": approved_args}) is True
    if approved:
        state.approve(pending)
    else:
        state.reject(pending)
    trace("approval_resumed", {"tool": pending.name, "approved": approved})
    result = await Runner.run(agent, state, hooks=hooks, run_config=config)
    if not approved:
        return make_report(request, evidence, rejected=True)
    receipt = _tool_outputs(result.to_input_list())["create_event_draft"]
    return make_report(request, evidence, draft=json.loads(receipt))
