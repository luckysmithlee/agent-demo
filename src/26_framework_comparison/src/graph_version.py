"""用 LangGraph 的节点、状态和检查点完成技术调研。"""

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langsmith import tracing_context
from typing_extensions import NotRequired, TypedDict

from research_shared import Report, ResearchContext, search_query


class ResearchState(TypedDict):
    """调用方提供主题，各节点依次补充证据和报告。"""

    topic: str
    evidence: NotRequired[list[dict[str, str]]]
    report: NotRequired[dict[str, object]]


def run(topic: str, context: ResearchContext, *, pause: bool = False) -> Report:
    """运行状态图，可在搜集完证据后暂停，确认后继续整理报告。"""

    def search(state: ResearchState) -> dict[str, list[dict[str, str]]]:
        return {"evidence": context.search(search_query(state["topic"]))}

    def synthesize(state: ResearchState) -> dict[str, dict[str, object]]:
        evidence = state["evidence"]
        if pause:
            # 恢复时会从本节点开头重跑，搜索已由上一个节点完成并写入检查点。
            interrupt({"source_ids": [source["id"] for source in evidence]})
        report = context.synthesize(state["topic"], evidence)
        return {"report": report.model_dump(mode="json")}

    builder = StateGraph(ResearchState)
    builder.add_node("search", search)
    builder.add_node("synthesize", synthesize)
    builder.add_edge(START, "search")
    builder.add_edge("search", "synthesize")
    builder.add_edge("synthesize", END)
    # shortcut: 检查点仅在本次运行中保留，需要跨进程续跑时换成 SQLite。
    app = builder.compile(checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": "research"}}

    def drive(graph_input: ResearchState | Command) -> None:
        """推进图直到暂停或完成，并显示各节点写入的状态字段。"""
        for chunk in app.stream(graph_input, config, stream_mode="updates", version="v2"):
            for node, update in chunk["data"].items():
                if node != "__interrupt__":
                    context.observe("graph_update", node=node, fields=sorted(update))

    with tracing_context(enabled=False):
        drive({"topic": topic})
        snapshot = app.get_state(config)
        if snapshot.interrupts:
            context.observe(
                "paused",
                fields=sorted(snapshot.values),
                next=list(snapshot.next),
                source_ids=snapshot.interrupts[0].value["source_ids"],
            )
            context.confirm()
            context.observe("resumed", next=list(snapshot.next))
            drive(Command(resume=True))
            snapshot = app.get_state(config)
    return Report.model_validate(snapshot.values["report"])
