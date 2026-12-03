"""让 Gemini 通过函数工具查询会议室示例数据。"""

from google.adk.agents.llm_agent import Agent

ROOM_AVAILABILITY = {"A201": True, "B105": False}


def get_current_room(room_id: str) -> dict:
    """查询会议室示例状态。编号忽略大小写，未收录时返回 not_found。"""
    room_id = room_id.strip().upper()
    if room_id not in ROOM_AVAILABILITY:
        return {"status": "not_found", "room_id": room_id}
    return {
        "status": "success",
        "room_id": room_id,
        "available": ROOM_AVAILABILITY[room_id],
    }


root_agent = Agent(
    model="gemini-flash-latest",
    name="root_agent",
    description="查询会议室的示例可用状态。",
    instruction=(
        "用户询问会议室是否可用时，调用 get_current_room 查询。"
        "用中文根据工具结果回答，说明这是示例数据。未收录时明确告知用户。"
    ),
    tools=[get_current_room],
)
