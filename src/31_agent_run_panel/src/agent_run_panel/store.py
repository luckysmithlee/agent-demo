"""运行仓库：保存事件日志和快照，管理工作线程、审批门和产物。

所有读写都在同一把锁下进行：工作线程追加事件，HTTP 线程读取快照、发起取消
和审批。条件变量让 SSE 连接在有新事件时被唤醒。

事件 id 从 1 开始连续递增，所以 `events[last_id:]` 恰好是 id 大于 last_id 的事件，
这也让浏览器重连时带上 `Last-Event-ID` 只补发缺失的部分。
"""

import copy
import threading
import time
import uuid
from dataclasses import dataclass, field
from urllib.parse import quote

from . import events as ev
from .agent import PLAN, TODO, AgentWorker
from .approvals import ApprovalGate, Decision
from .state import CANCELLING, TERMINAL_STATUSES, WAITING_APPROVAL, RunState


class RunNotFound(KeyError):
    """运行 id 不存在。"""


class RunActiveError(Exception):
    """已有运行尚未结束时不能再创建新运行。"""


class NoPendingApprovalError(Exception):
    """当前没有等待审批的工具调用。"""


class NotCancellableError(Exception):
    """运行已经结束，无法取消。"""


@dataclass
class Artifact:
    """保存在内存中的产物；字节内容不进入事件日志。"""

    name: str
    content: bytes
    mime: str


@dataclass
class RunRecord:
    """一次运行在服务端的全部数据：事件日志、归约后的状态和运行时对象。"""

    run_id: str
    state: RunState
    cancel_event: threading.Event
    events: list[dict] = field(default_factory=list)
    gate: ApprovalGate | None = None
    worker: AgentWorker | None = None
    artifacts: dict[str, Artifact] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=lambda: {"msg": 0, "tc": 0})

    @property
    def last_id(self) -> int:
        return self.events[-1]["id"] if self.events else 0


def guess_mime(name: str) -> str:
    lower = name.lower()
    if lower.endswith(".md"):
        return "text/markdown; charset=utf-8"
    if lower.endswith(".json"):
        return "application/json; charset=utf-8"
    return "text/plain; charset=utf-8"


class RunStore:
    """所有运行的数据仓库。线程安全：公开方法内部持锁。"""

    def __init__(self, *, delay_scale: float = 1.0) -> None:
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._runs: dict[str, RunRecord] = {}
        self._current: str | None = None
        self._delay_scale = delay_scale

    @staticmethod
    def now_ms() -> int:
        return int(time.time() * 1000)

    def _get(self, run_id: str) -> RunRecord:
        """调用方需持有锁。"""
        try:
            return self._runs[run_id]
        except KeyError:
            raise RunNotFound("运行不存在。") from None

    # ---- 创建与事件 ----

    def create_run(self, task: str) -> RunRecord:
        """创建运行并启动工作线程；已有活动运行时抛出 RunActiveError。"""
        if not isinstance(task, str) or not task.strip():
            raise ValueError("任务不能为空。")
        task = task.strip()
        if len(task) > 500:
            raise ValueError("任务描述不能超过 500 字。")
        with self._cond:
            if self._current is not None and self._get(self._current).state.status not in TERMINAL_STATUSES:
                raise RunActiveError(f"运行 {self._current} 尚未结束，请先取消或等待完成。")
            run_id = uuid.uuid4().hex[:12]
            record = RunRecord(run_id=run_id, state=RunState(run_id=run_id), cancel_event=threading.Event())
            self._runs[run_id] = record
            self._current = run_id
            self._emit_locked(
                record,
                ev.RUN_STARTED,
                run_id=run_id,
                task=task,
                plan=[dict(step) for step in PLAN],
                todo=[dict(item) for item in TODO],
            )
        record.worker = AgentWorker(self, run_id, record.cancel_event, delay_scale=self._delay_scale)
        record.worker.start()
        return record

    def emit(self, run_id: str, kind: str, **data) -> dict:
        """追加一个事件：分配 id、归约到状态、唤醒所有 SSE 连接。"""
        with self._cond:
            record = self._get(run_id)
            return self._emit_locked(record, kind, **data)

    def _emit_locked(self, record: RunRecord, kind: str, **data) -> dict:
        event = {"id": record.last_id + 1, "ts": self.now_ms(), "type": kind, **data}
        record.events.append(event)
        record.state.apply(event)
        self._cond.notify_all()
        return event

    def next_message_id(self, run_id: str) -> str:
        with self._lock:
            record = self._get(run_id)
            record.counters["msg"] += 1
            return f"msg-{record.counters['msg']}"

    def next_tool_call_id(self, run_id: str) -> str:
        with self._lock:
            record = self._get(run_id)
            record.counters["tc"] += 1
            return f"tc-{record.counters['tc']}"

    # ---- 读取 ----

    def record(self, run_id: str) -> RunRecord:
        with self._lock:
            return self._get(run_id)

    def events_after(self, run_id: str, last_id: int = 0) -> list[dict]:
        """返回 id 大于 last_id 的事件副本。"""
        with self._lock:
            return copy.deepcopy(self._get(run_id).events[last_id:])

    def wait_for_events(self, run_id: str, last_id: int, timeout: float) -> list[dict]:
        """阻塞到出现新事件或超时，返回这些事件；SSE 线程据此推送。"""
        with self._cond:
            record = self._get(run_id)
            if record.last_id <= last_id:
                self._cond.wait(timeout)
            return copy.deepcopy(record.events[last_id:])

    def wait_for(self, run_id: str, predicate, timeout: float = 5.0) -> list[dict]:
        """阻塞直到快照满足条件或运行结束，返回当前事件副本；测试和演示用。"""
        deadline = time.monotonic() + timeout
        with self._cond:
            record = self._get(run_id)
            while not predicate(record.state) and record.state.status not in TERMINAL_STATUSES:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(remaining)
            return copy.deepcopy(record.events)

    def snapshot(self, run_id: str) -> dict:
        """快照 = 归约后的状态 + 工作线程存活情况。"""
        with self._lock:
            record = self._get(run_id)
            snapshot = record.state.snapshot()
            snapshot["worker_alive"] = record.worker is not None and record.worker.is_alive()
            snapshot["event_count"] = len(record.events)
            return snapshot

    def current(self) -> dict:
        """最近一次运行；页面刷新后前端据此决定连接哪个事件流。"""
        with self._lock:
            if self._current is None:
                return {"run_id": None, "status": None}
            return {"run_id": self._current, "status": self._get(self._current).state.status}

    # ---- 控制 ----

    def cancel(self, run_id: str) -> None:
        """发出取消请求：置位标志并唤醒审批门；run_cancelled 由工作线程自己发出。"""
        with self._cond:
            record = self._get(run_id)
            if record.state.status in TERMINAL_STATUSES:
                raise NotCancellableError("运行已经结束，无法取消。")
            if record.state.status == CANCELLING:
                return
            record.cancel_event.set()
            self._emit_locked(record, ev.CANCEL_REQUESTED)
            if record.gate is not None:
                record.gate.wake()

    def finish_run(self, run_id: str, cancel_event: threading.Event) -> str:
        """在工作线程退出时原子地决定完成还是取消，避免 cancel_requested 后又写 run_completed。"""
        with self._cond:
            record = self._get(run_id)
            if record.state.status in TERMINAL_STATUSES:
                return record.state.status
            if cancel_event.is_set() or record.state.status == CANCELLING:
                self._emit_locked(record, ev.RUN_CANCELLED)
            else:
                self._emit_locked(record, ev.RUN_COMPLETED)
            return record.state.status

    def open_approval(self, run_id: str, tool_call_id: str, name: str, args: dict, reason: str) -> ApprovalGate:
        """工作线程申请审批：登记闸门并发出事件，随后在闸门上阻塞。"""
        with self._cond:
            record = self._get(run_id)
            gate = ApprovalGate(record.cancel_event)
            record.gate = gate
            self._emit_locked(record, ev.APPROVAL_REQUESTED, tool_call_id=tool_call_id, name=name, args=args, reason=reason)
            return gate

    def resolve_approval(
        self,
        run_id: str,
        decision: str,
        edited_args: dict | None = None,
        *,
        tool_call_id: str,
    ) -> str:
        """处理 Approve、Reject 或 Edit Action。

        决定事件在锁内发出并先于闸门放行，保证它排在后续工具事件之前。
        `tool_call_id` 指向用户看到的那次审批；锁内核对可防止页面延迟或两个标签页
        把上一项的决定（尤其是编辑参数）应用到下一项工具调用。返回被审批的 tool_call_id。
        """
        if decision not in ("approve", "reject"):
            raise ValueError("decision 只能是 approve 或 reject。")
        if decision == "reject":
            edited_args = None
        if edited_args is not None and not isinstance(edited_args, dict):
            raise ValueError("args 必须是 JSON 对象。")
        if not isinstance(tool_call_id, str) or not tool_call_id.strip():
            raise ValueError("tool_call_id 必须是非空字符串。")
        with self._cond:
            record = self._get(run_id)
            pending = record.state.pending_approval
            if record.gate is None or pending is None or record.state.status != WAITING_APPROVAL:
                raise NoPendingApprovalError("当前没有等待审批的操作。")
            if tool_call_id != pending["tool_call_id"]:
                raise NoPendingApprovalError("审批请求对应的工具调用已经结束，请刷新后重试。")
            gate = record.gate
            tool_call_id = pending["tool_call_id"]
            if decision == "approve":
                final_args = edited_args if edited_args is not None else pending["args"]
                self._emit_locked(
                    record,
                    ev.APPROVAL_RESOLVED,
                    tool_call_id=tool_call_id,
                    decision="approved",
                    edited=edited_args is not None,
                    args=final_args,
                )
                gate.resolve(Decision(approve=True, edited=edited_args is not None, args=final_args))
            else:
                self._emit_locked(record, ev.APPROVAL_RESOLVED, tool_call_id=tool_call_id, decision="rejected", edited=False)
                gate.resolve(Decision(approve=False))
            record.gate = None
            return tool_call_id

    # ---- 产物 ----

    def add_artifact(self, run_id: str, name: str, content: str | bytes) -> dict:
        with self._cond:
            record = self._get(run_id)
            data = content.encode("utf-8") if isinstance(content, str) else content
            mime = guess_mime(name)
            record.artifacts[name] = Artifact(name=name, content=data, mime=mime)
            info = {"name": name, "size": len(data), "mime": mime, "url": f"/api/runs/{run_id}/artifacts/{quote(name)}"}
            self._emit_locked(record, ev.ARTIFACT_CREATED, **info)
            return info

    def get_artifact(self, run_id: str, name: str) -> Artifact | None:
        with self._lock:
            return self._get(run_id).artifacts.get(name)

    def artifact_names(self, run_id: str) -> list[str]:
        with self._lock:
            return list(self._get(run_id).artifacts)
