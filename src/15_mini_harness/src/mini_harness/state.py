"""保存运行进度、工具观察和最终结果。"""

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Literal
from uuid import uuid4


@dataclass(frozen=True)
class Observation:
    """提供给下一轮模型的工具结果、拒绝原因或错误。"""

    tool: str | None
    status: Literal["ok", "denied", "error"]
    text: str


@dataclass(frozen=True)
class RunResult:
    """用运行 ID 关联最终答复、状态快照和 Trace。"""

    run_id: str
    status: str
    answer: str


@dataclass
class RunState:
    """一次运行的可变进度，设置结果即结束循环。"""

    run_id: str
    task: str
    turns: int = 0
    observations: list[Observation] = field(default_factory=list)
    result: RunResult | None = None

    @property
    def done(self) -> bool:
        return self.result is not None


class MemoryStateStore:
    """在进程内保存每次运行的最新快照。"""

    def __init__(self) -> None:
        self._states: dict[str, RunState] = {}

    async def create(self, task: str) -> RunState:
        state = RunState(uuid4().hex, task)
        await self.save(state)
        return state

    async def save(self, state: RunState) -> None:
        # 隔离运行中的对象，确保未保存的修改不会出现在快照里。
        self._states[state.run_id] = deepcopy(state)

    async def load(self, run_id: str) -> RunState:
        """读取独立快照；运行 ID 不存在时抛出 KeyError。"""
        return deepcopy(self._states[run_id])
