"""用函数工具提供可核查的会议室示例数据。"""

from agents import Agent, ModelSettings, function_tool

ROOMS = {
    "A201": {"capacity": 120, "available": True},
    "B105": {"capacity": 60, "available": False},
}


@function_tool
def get_room_status(room_id: str) -> str:
    """根据会议室编号查询示例容量和可用状态；不存在时返回未找到。"""
    normalized_id = room_id.strip().upper()
    room = ROOMS.get(normalized_id)
    if room is None:
        return f"Room {normalized_id} not found"
    return (
        f"room={normalized_id}, capacity={room['capacity']}, "
        f"available={room['available']}"
    )


agent = Agent(
    name="Venue Assistant",
    instructions=(
        "你是会议室信息助手。容量和可用状态只能根据 get_room_status 的结果回答，"
        "不得猜测或补充未知事实。未找到会议室时明确告知用户。"
        "根据查询结果判断容量是否满足人数，并说明数据是示例数据。"
    ),
    tools=[get_room_status],
    model_settings=ModelSettings(tool_choice="required"),
)
