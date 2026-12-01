"""串联模型决策、工作区工具、审批和按轮保存的状态。"""

from dataclasses import dataclass
from typing import Protocol

from .approvals import Approver, deny_write
from .context import ContextLimit, build_context
from .state import MemoryStateStore, Observation, RunResult, RunState
from .tools import ToolCall, ToolError, Tools
from .trace import Trace
from .workspace import Workspace


@dataclass(frozen=True)
class FinalAnswer:
    """模型用非空文本结束运行。"""

    text: str


class Model(Protocol):
    """约定模型接收 JSON 上下文和已注册工具的描述。"""

    async def decide(self, *, context: str, tools: list[dict]) -> ToolCall | FinalAnswer:
        ...


@dataclass(frozen=True)
class Limits:
    """为一次运行限制模型轮次和每轮上下文字符数。"""

    max_turns: int = 8
    max_context_chars: int = 8_000

    def __post_init__(self) -> None:
        if type(self.max_turns) is not int or self.max_turns < 1:
            raise ValueError("轮次上限必须为正整数。")
        if type(self.max_context_chars) is not int or self.max_context_chars < 1:
            raise ValueError("上下文预算必须为正整数。")

    def check(self, state: RunState) -> bool:
        """返回当前状态是否还有下一次模型调用的额度。"""
        return state.turns < self.max_turns


class MiniHarness:
    """每轮先构建上下文，再执行一项决策并保存进度。"""

    def __init__(
        self,
        model: Model,
        tools: Tools,
        workspace: Workspace,
        state_store: MemoryStateStore,
        limits: Limits,
        *,
        approve: Approver = deny_write,
    ) -> None:
        self.model = model
        self.tools = tools
        self.workspace = workspace
        self.state_store = state_store
        self.limits = limits
        self.approve = approve
        self.trace = Trace()

    async def run(self, task: str) -> RunResult:
        """执行任务并返回终态；空任务在创建状态前抛出 ValueError。"""
        if not isinstance(task, str) or not task.strip():
            raise ValueError("任务不能为空。")
        state = await self.state_store.create(task)
        self.trace.record(state.run_id, "run_started", state.turns)
        while not state.done:
            await self._step(state)
            await self.state_store.save(state)

        assert state.result is not None
        self.trace.record(state.run_id, "run_finished", state.turns, status=state.result.status)
        return state.result

    async def _step(self, state: RunState) -> None:
        """在调用模型前检查轮次和上下文，避免发出超预算请求。"""
        if not self.limits.check(state):
            state.result = RunResult(state.run_id, "turn_limit", "已达到模型轮次上限。")
            return
        try:
            context = build_context(state, self.limits.max_context_chars)
        except ContextLimit as exc:
            state.result = RunResult(state.run_id, "context_limit", str(exc))
            return

        state.turns += 1
        schemas = self.tools.schemas()
        try:
            decision = await self.model.decide(context=context, tools=schemas)
        except Exception:
            state.result = RunResult(state.run_id, "model_error", "模型调用失败。")
            return
        await self.apply(decision, state)

    async def apply(self, decision: ToolCall | FinalAnswer, state: RunState) -> None:
        """验证决策，取得写入批准后执行工具，并记录观察。"""
        if isinstance(decision, ToolCall):
            await self._call_tool(decision, state)
        elif isinstance(decision, FinalAnswer) and isinstance(decision.text, str) and decision.text.strip():
            state.result = RunResult(state.run_id, "completed", decision.text)
        else:
            state.result = RunResult(state.run_id, "invalid_decision", "模型决策无效。")

    async def _call_tool(self, decision: ToolCall, state: RunState) -> None:
        try:
            self.tools.validate(decision)
        except ToolError as exc:
            self._observe(state, Observation(None, "error", str(exc)))
            return

        # 审批等待期间使用已校验的参数快照，隔离模型或审批回调持有的字典。
        call = ToolCall(decision.name, decision.arguments.copy())
        if self.tools.requires_approval(call.name):
            try:
                approved = await self.approve(ToolCall(call.name, call.arguments.copy()))
            except Exception:
                self.trace.record(state.run_id, "approval", state.turns, tool=call.name, status="error")
                self._observe(state, Observation(call.name, "error", "审批调用失败，写入未执行。"))
                return
            status = "approved" if approved is True else "denied"
            self.trace.record(state.run_id, "approval", state.turns, tool=call.name, status=status)
            if approved is not True:
                self._observe(state, Observation(call.name, "denied", "写入未获批准。"))
                return

        try:
            text = self.tools.call(call, self.workspace)
        except ToolError as exc:
            self._observe(state, Observation(call.name, "error", str(exc)))
        else:
            self._observe(state, Observation(call.name, "ok", text))

    def _observe(self, state: RunState, observation: Observation) -> None:
        state.observations.append(observation)
        self.trace.record(
            state.run_id, "tool_result", state.turns, tool=observation.tool, status=observation.status
        )
