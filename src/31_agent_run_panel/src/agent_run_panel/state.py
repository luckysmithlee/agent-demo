"""把事件归约成运行状态。

服务端用 `RunState.apply` 生成快照；前端 `app.js` 里的 `reduce` 是同一套规则的
JavaScript 版本。两边必须保持一致，刷新页面时重放事件才能得到相同的状态。
"""

from dataclasses import asdict, dataclass, field
import copy

from . import events as ev

# 运行状态
RUNNING = "running"
WAITING_APPROVAL = "waiting_approval"
CANCELLING = "cancelling"
COMPLETED = "completed"
CANCELLED = "cancelled"
FAILED = "failed"
TERMINAL_STATUSES = frozenset({COMPLETED, CANCELLED, FAILED})

# 模拟计价：每百万 token 的美元单价
INPUT_USD_PER_M = 0.15
OUTPUT_USD_PER_M = 0.60


def estimate_cost(input_tokens: int, output_tokens: int) -> float:
    """按累计 token 数估算费用，保留 6 位小数。"""
    usd = input_tokens / 1_000_000 * INPUT_USD_PER_M + output_tokens / 1_000_000 * OUTPUT_USD_PER_M
    return round(usd, 6)


def _entry(items: list[dict], key: str, value) -> dict:
    """按 key 查找条目；事件顺序正确时一定能找到，找不到说明归约规则有误。"""
    for item in items:
        if item[key] == value:
            return item
    raise KeyError(f"事件引用了不存在的条目：{key}={value!r}")


@dataclass
class RunState:
    """一次运行的可快照状态。字段与前端 `initialState()` 一一对应。"""

    run_id: str
    task: str = ""
    status: str = RUNNING
    started_at: int = 0
    ended_at: int | None = None
    plan: list[dict] = field(default_factory=list)
    todo: list[dict] = field(default_factory=list)
    messages: list[dict] = field(default_factory=list)
    tool_calls: list[dict] = field(default_factory=list)
    artifacts: list[dict] = field(default_factory=list)
    cost: dict = field(
        default_factory=lambda: {"input_tokens": 0, "output_tokens": 0, "usd": 0.0}
    )
    pending_approval: dict | None = None
    error: str | None = None

    def apply(self, event: dict) -> None:
        """按事件类型更新状态。事件必须按 id 顺序应用。"""
        kind = event["type"]
        if kind == ev.RUN_STARTED:
            self.run_id = event["run_id"]
            self.task = event["task"]
            self.started_at = event["ts"]
            self.status = RUNNING
            self.plan = [dict(step) for step in event["plan"]]
            self.todo = [dict(item) for item in event["todo"]]
        elif kind == ev.PLAN_UPDATED:
            _entry(self.plan, "id", event["step_id"])["status"] = event["status"]
        elif kind == ev.TODO_UPDATED:
            _entry(self.todo, "id", event["todo_id"])["status"] = event["status"]
        elif kind == ev.MESSAGE_START:
            self.messages.append(
                {"id": event["message_id"], "role": event.get("role", "assistant"), "text": "", "streaming": True}
            )
        elif kind == ev.MESSAGE_DELTA:
            _entry(self.messages, "id", event["message_id"])["text"] += event["text"]
        elif kind == ev.MESSAGE_END:
            _entry(self.messages, "id", event["message_id"])["streaming"] = False
        elif kind == ev.TOOL_CALL_START:
            self.tool_calls.append(
                {
                    "id": event["tool_call_id"],
                    "name": event["name"],
                    "args": copy.deepcopy(event["args"]),
                    "risk": event["risk"],
                    "status": "running",
                    "output": "",
                    "started_at": event["ts"],
                    "duration_ms": None,
                    "wait_ms": 0,
                    "edited": False,
                }
            )
        elif kind == ev.TOOL_CALL_DELTA:
            _entry(self.tool_calls, "id", event["tool_call_id"])["output"] += event["text"]
        elif kind == ev.TOOL_CALL_END:
            call = _entry(self.tool_calls, "id", event["tool_call_id"])
            call["status"] = event["status"]
            call["duration_ms"] = event["duration_ms"]
            call["wait_ms"] = event.get("wait_ms", 0)
        elif kind == ev.APPROVAL_REQUESTED:
            _entry(self.tool_calls, "id", event["tool_call_id"])["status"] = "waiting_approval"
            self.pending_approval = {
                "tool_call_id": event["tool_call_id"],
                "name": event["name"],
                "args": copy.deepcopy(event["args"]),
                "reason": event["reason"],
                "requested_at": event["ts"],
            }
            self.status = WAITING_APPROVAL
        elif kind == ev.APPROVAL_RESOLVED:
            call = _entry(self.tool_calls, "id", event["tool_call_id"])
            if event["decision"] == "approved":
                call["status"] = "running"
                if event.get("edited"):
                    # Edit Action：界面时间线展示的是最终执行的参数
                    call["args"] = copy.deepcopy(event["args"])
                    call["edited"] = True
            else:
                call["status"] = "rejected"
            self.pending_approval = None
            if self.status == WAITING_APPROVAL:
                self.status = RUNNING
        elif kind == ev.ARTIFACT_CREATED:
            # 同名产物按名称覆盖，重放时后者替换前者即可得到最终状态
            self.artifacts = [a for a in self.artifacts if a["name"] != event["name"]]
            self.artifacts.append(
                {"name": event["name"], "size": event["size"], "mime": event["mime"], "url": event["url"]}
            )
        elif kind == ev.COST_UPDATED:
            self.cost = {
                "input_tokens": event["input_tokens"],
                "output_tokens": event["output_tokens"],
                "usd": event["usd"],
            }
        elif kind == ev.CANCEL_REQUESTED:
            # 此时只是发出请求，工作线程真正停下后才产生 run_cancelled
            if self.status not in TERMINAL_STATUSES:
                self.status = CANCELLING
        elif kind == ev.RUN_COMPLETED:
            self.status = COMPLETED
            self.ended_at = event["ts"]
        elif kind == ev.RUN_CANCELLED:
            self.status = CANCELLED
            self.ended_at = event["ts"]
            self._close_open_items()
        elif kind == ev.RUN_FAILED:
            self.status = FAILED
            self.ended_at = event["ts"]
            self.error = event.get("error", "未知错误")
            self._close_open_items()

    def _close_open_items(self) -> None:
        """运行被取消或失败时，收口尚未结束的消息和工具调用。"""
        self.pending_approval = None
        for call in self.tool_calls:
            if call["status"] in ("running", "waiting_approval"):
                call["status"] = "cancelled"
        for message in self.messages:
            message["streaming"] = False

    def snapshot(self) -> dict:
        """返回深拷贝的快照，调用方修改不会影响内部状态。"""
        return asdict(self)
