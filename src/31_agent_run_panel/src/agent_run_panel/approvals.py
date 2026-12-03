"""审批门：工作线程在危险工具前阻塞，直到控制面给出决定或运行被取消。

Python 线程无法被强制终止，取消是协作式的：`cancel_event` 置位后，工作线程在
最近的检查点抛出 `RunCancelled` 并退出。
"""

import threading
from dataclasses import dataclass


class RunCancelled(Exception):
    """协作式取消信号：工作线程在检查点发现取消请求后抛出，结束运行。"""


@dataclass(frozen=True)
class Decision:
    """一次审批的结论。approve 为真时 args 是最终执行的参数。"""

    approve: bool
    edited: bool = False
    args: dict | None = None


class ApprovalGate:
    """一次性的审批闸门，同一时刻只服务一个工具调用。"""

    def __init__(self, cancel_event: threading.Event) -> None:
        self._cancel_event = cancel_event
        self._done = threading.Event()
        self._decision: Decision | None = None

    def resolve(self, decision: Decision) -> None:
        """记录决定并唤醒等待的工作线程。"""
        self._decision = decision
        self._done.set()

    def wake(self) -> None:
        """取消运行时唤醒在闸门上等待的线程；没有决定等同于取消。"""
        self._done.set()

    def wait(self) -> Decision:
        """阻塞直到收到决定或运行被取消；被取消时抛出 RunCancelled。"""
        if self._cancel_event.is_set():
            raise RunCancelled()
        self._done.wait()
        if self._cancel_event.is_set() or self._decision is None:
            raise RunCancelled()
        return self._decision
