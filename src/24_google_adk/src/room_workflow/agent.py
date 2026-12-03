"""用 ADK Workflow 按会议室查询结果执行条件分支。"""

from google.adk import Event, Workflow
from google.adk.workflow import START

from room_agent.agent import get_current_room


def lookup_room(node_input: str) -> Event:
    """查询用户输入的编号，用 route 选择分支并用 output 传递查询结果。"""
    room = get_current_room(node_input)
    return Event(route="candidate" if room.get("available") else "skip", output=room)


def keep_candidate(node_input: dict) -> Event:
    """将可用房间列为候选，同时产生用户消息和结构化结果。"""
    return Event(
        message=f"{node_input['room_id']} 在示例数据中可用，列为候选。",
        output={**node_input, "decision": "candidate"},
    )


def skip_room(node_input: dict) -> Event:
    """跳过不可用或未收录的房间，保留查询状态供调用方区分。"""
    reason = "在示例数据中不可用" if node_input["status"] == "success" else "未收录于示例数据"
    return Event(
        message=f"{node_input['room_id']} {reason}，跳过。",
        output={**node_input, "decision": "skip"},
    )


root_agent = Workflow(
    name="room_workflow",
    edges=[
        (START, lookup_room),
        (lookup_room, {"candidate": keep_candidate, "skip": skip_room}),
    ],
)
