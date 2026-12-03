"""用 LangGraph 把证据收集、草案审批和 MCP 写入编排为显式状态图。"""

from typing import Literal

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langsmith import tracing_context
from typing_extensions import NotRequired, TypedDict

from .workflow import Confirm, EventRequest, ToolClient, Trace, check_evidence, draft_args, make_report, read_calls


class EventState(TypedDict):
    """各节点依次记录证据、人工决定、写入结果和最终报告。"""

    draft_args: NotRequired[dict]
    evidence: NotRequired[dict[str, dict]]
    approved: NotRequired[bool]
    draft: NotRequired[dict]
    report: NotRequired[dict]


async def run(request: EventRequest, client: ToolClient, *, confirm: Confirm, trace: Trace) -> dict:
    """运行一次策划，返回最终报告；只接受宿主回调明确返回 True 作为批准。"""
    request = request.model_copy()

    async def observe(state: EventState) -> EventState:
        evidence = {name: await client.call(name, args) for name, args in read_calls(request).items()}
        return {"evidence": evidence}

    def decide(state: EventState) -> Literal["approval", "verify"]:
        if request.save_draft and not check_evidence(request, state["evidence"]):
            return "approval"
        return "verify"

    def approval(state: EventState) -> EventState:
        preview = make_report(request, state["evidence"])
        preview["draft_args"] = state["draft_args"].copy()
        # 恢复会重跑审批节点；把 MCP 写入放在获批后才到达的独立节点。
        return {"approved": interrupt(preview) is True}

    async def save(state: EventState) -> EventState:
        return {"draft": await client.call("create_event_draft", state["draft_args"])}

    def verify(state: EventState) -> EventState:
        report = make_report(
            request, state["evidence"], draft=state.get("draft"), rejected=state.get("approved") is False,
        )
        return {"report": report}

    builder = StateGraph(EventState)
    builder.add_node("observe", observe)
    builder.add_node("approval", approval)
    builder.add_node("save", save)
    builder.add_node("verify", verify)
    builder.add_edge(START, "observe")
    builder.add_conditional_edges("observe", decide)
    builder.add_conditional_edges(
        "approval", lambda state: "save" if state["approved"] else "verify", ["save", "verify"],
    )
    builder.add_edge("save", "verify")
    builder.add_edge("verify", END)
    # shortcut: 检查点只在本次运行中保留，需要跨进程恢复时换成持久化检查点。
    graph = builder.compile(checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": "event-planning"}}

    async def drive(graph_input: EventState | Command) -> None:
        async for chunk in graph.astream(graph_input, config, stream_mode="updates", version="v2"):
            for node, update in chunk["data"].items():
                if node != "__interrupt__":
                    trace("graph_update", {"node": node, "fields": sorted(update)})

    with tracing_context(enabled=False):
        await drive({"draft_args": draft_args(request)})
        snapshot = await graph.aget_state(config)
        if snapshot.interrupts:
            trace("paused", {"next": list(snapshot.next), "fields": sorted(snapshot.values)})
            approved = confirm(snapshot.interrupts[0].value) is True
            trace("resumed", {"next": list(snapshot.next), "approved": approved})
            await drive(Command(resume=approved))
            snapshot = await graph.aget_state(config)
    return snapshot.values["report"]
