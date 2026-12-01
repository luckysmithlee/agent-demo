"""记录可串联的运行事件，避免保存任务、文件路径或正文。"""


class Trace:
    """以运行 ID 和轮次记录流程中的关键状态。"""

    def __init__(self) -> None:
        self.events: list[dict[str, str | int]] = []

    def record(
        self, run_id: str, event: str, turn: int, *, tool: str | None = None, status: str | None = None
    ) -> None:
        item: dict[str, str | int] = {"run_id": run_id, "event": event, "turn": turn}
        if tool is not None:
            item["tool"] = tool
        if status is not None:
            item["status"] = status
        self.events.append(item)
