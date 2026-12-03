"""用显式状态图编排协会公告审批，并通过 SQLite 检查点跨进程续跑。"""

import argparse
import json
from typing import Literal

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from typing_extensions import NotRequired, TypedDict


class State(TypedDict):
    """标题和角色由调用方提供，其余字段由走到的节点逐步写入。"""

    title: str
    role: Literal["organizer", "member"]
    allowed: NotRequired[bool]
    draft: NotRequired[str]
    approved: NotRequired[bool]
    published_title: NotRequired[str]
    verified: NotRequired[bool]


def check_permission(state: State) -> dict[str, bool]:
    """只有活动组织者能提交公告审批。"""
    return {"allowed": state["role"] == "organizer"}


def analyze(state: State) -> dict[str, str]:
    """用固定规则生成待审批的公告，模拟 Agent 分析节点。"""
    return {"draft": f"活动公告｜{state['title']}"}


def approval(state: State) -> dict[str, bool]:
    """暂停并交出草案，恢复后仅接受布尔值 True 作为批准。"""
    # 恢复会从节点开头重跑，因此在中断前只读取状态。
    decision = interrupt({"question": "批准发布这份公告吗？", "draft": state["draft"]})
    return {"approved": decision is True}


def execute(state: State) -> dict[str, str]:
    """把批准的草案写入图状态，模拟公告发布。"""
    return {"published_title": state["draft"]}


def verify(state: State) -> dict[str, bool]:
    """检查模拟发布的内容是否与审批时的草案一致。"""
    return {"verified": state["published_title"] == state["draft"]}


def build_graph(checkpointer: SqliteSaver):
    """编译状态图，由调用方在执行期间保持检查点连接打开。"""
    graph = StateGraph(State)
    graph.add_node("check_permission", check_permission)
    graph.add_node("analyze", analyze)
    graph.add_node("approval", approval)
    graph.add_node("execute", execute)
    graph.add_node("verify", verify)
    graph.add_edge(START, "check_permission")
    graph.add_conditional_edges(
        "check_permission", lambda state: state["allowed"], {True: "analyze", False: END}
    )
    graph.add_edge("analyze", "approval")
    graph.add_conditional_edges(
        "approval", lambda state: state["approved"], {True: "execute", False: END}
    )
    graph.add_edge("execute", "verify")
    graph.add_edge("verify", END)
    return graph.compile(checkpointer=checkpointer)


def main() -> None:
    """启动或恢复一次工作流，并以 JSON 输出状态及待审批内容。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, help="SQLite 检查点文件路径")
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("start", help="启动公告审批")
    start.add_argument("thread_id")
    start.add_argument("--role", required=True, choices=("organizer", "member"))
    start.add_argument("--title", required=True)
    resume = commands.add_parser("resume", help="提交审批决定并继续运行")
    resume.add_argument("thread_id")
    resume.add_argument("decision", choices=("approve", "reject"))
    args = parser.parse_args()

    if not args.thread_id.strip():
        parser.error("thread_id 不能为空。")
    if args.command == "start" and not args.title.strip():
        parser.error("公告标题不能为空。")

    config = {"configurable": {"thread_id": args.thread_id}}
    with SqliteSaver.from_conn_string(args.db) as checkpointer:
        app = build_graph(checkpointer)
        snapshot = app.get_state(config)
        if args.command == "start":
            if snapshot.created_at is not None:
                parser.error("该 thread_id 已存在，请为新工作流使用新的标识。")
            graph_input = {"title": args.title, "role": args.role}
        else:
            if not snapshot.interrupts:
                parser.error("该 thread_id 没有等待审批的工作流。")
            graph_input = Command(resume=args.decision == "approve")

        # 确保本步检查点落盘后再执行下一步，便于观察可恢复的状态边界。
        result = app.invoke(graph_input, config, version="v2", durability="sync")
        output = {"state": result.value}
        if result.interrupts:
            output["interrupts"] = [pending.value for pending in result.interrupts]
        print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
