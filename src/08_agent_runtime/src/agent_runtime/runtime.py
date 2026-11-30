"""有界的模型决策、权限检查、工具执行和观察闭环。"""

import json
import logging
import multiprocessing
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from .tools import NoteTools

MAX_TURNS = 8
MAX_TOOL_CALLS = 12
MAX_CONTEXT_CHARS = 30000
MAX_TOOL_RESULT_CHARS = 4000
MAX_REPEATED_CALLS = 2
logger = logging.getLogger(__name__)


class ToolCall(BaseModel):
    """模型请求的白名单工具与参数。"""
    model_config = ConfigDict(extra="forbid")
    name: Literal["search_notes", "read_note", "save_report"]
    arguments: dict[str, Any]


class Decision(BaseModel):
    """一次决策只能包含工具调用或最终答复。"""
    model_config = ConfigDict(extra="forbid")
    kind: Literal["tool", "final"]
    tool_call: ToolCall | None = None
    final_answer: str | None = None

    @model_validator(mode="after")
    def check_choice(self):
        if self.kind == "tool" and (self.tool_call is None or self.final_answer is not None):
            raise ValueError("tool 决策必须且只能包含 tool_call")
        if self.kind == "final" and (self.tool_call is not None or not self.final_answer or not self.final_answer.strip()):
            raise ValueError("final 决策必须且只能包含非空 final_answer")
        return self


@dataclass
class RunResult:
    """最终状态、答复、模型和工具调用次数以及结构化事件。"""
    status: str
    answer: str
    turns: int = 0
    tool_calls: int = 0
    invalid_schema_count: int = 0
    events: list[dict] = field(default_factory=list)


def _worker(connection, tools):
    """独立进程负责所有工具，使超时后可终止仍在运行的副作用。"""
    try:
        while True:
            call = connection.recv()
            if call is None:
                return
            try:
                value = getattr(tools, call["name"])(**call["arguments"])
                result = {"ok": True, "result": value}
                # 只发送有界文本，避免 IPC 与后续上下文被工具输出撑大。
                payload = json.dumps(result, ensure_ascii=False, default=str)
                if len(payload) > MAX_TOOL_RESULT_CHARS:
                    low, high = 0, min(len(payload), MAX_TOOL_RESULT_CHARS)
                    while low < high:
                        middle = (low + high + 1) // 2
                        candidate = {"ok": True, "result": payload[:middle] + "…[截断]"}
                        if len(json.dumps(candidate, ensure_ascii=False)) <= MAX_TOOL_RESULT_CHARS:
                            low = middle
                        else:
                            high = middle - 1
                    result = {"ok": True, "result": payload[:low] + "…[截断]"}
            except Exception as exc:
                result = {"ok": False, "error": f"工具调用失败：{type(exc).__name__}: {str(exc)[:300]}"}
            connection.send(result)
    except (EOFError, BrokenPipeError):
        return
    finally:
        connection.close()


def run_agent(user_input: str, model: Callable[[str], Any], tools: Any, *, tool_timeout: float = 2.0) -> RunResult:
    """运行闭环；模型接收上下文字符串，返回 JSON、字典或 Decision。

    工具对象是可信的本地实现；生产环境应使用受限目录的 NoteTools。
    工具超时会终止执行进程；后续调用可启动新进程重试。
    """
    if not isinstance(user_input, str) or not user_input.strip():
        raise ValueError("用户输入不能为空")
    if tool_timeout <= 0:
        raise ValueError("tool_timeout 必须大于零")
    context = f"用户请求：{user_input}\n"
    result = RunResult("", "")
    repeated: dict[str, int] = {}
    parent = None
    process = None
    failures: dict[str, str] = {}
    saved = False

    def event(event_type: str, **details: Any) -> None:
        item = {"event": event_type, **details}
        result.events.append(item)
        logger.info(json.dumps(item, ensure_ascii=False))

    def finish(status: str, answer: str) -> RunResult:
        result.status, result.answer = status, answer
        event("finish", status=status, turns=result.turns, tool_calls=result.tool_calls)
        return result

    try:
        if len(context) > MAX_CONTEXT_CHARS:
            return finish("context_limit", "输入超过上下文长度限制。")
        for _ in range(MAX_TURNS):
            result.turns += 1
            try:
                raw = model(context)
            except Exception:
                return finish("model_error", "模型调用失败，任务未完成。")
            try:
                if isinstance(raw, str):
                    raw = json.loads(raw)
                decision = Decision.model_validate(raw)
            except (ValidationError, ValueError, TypeError):
                result.invalid_schema_count += 1
                event("invalid_schema", turn=result.turns)
                return finish("invalid_schema", "模型决策格式无效，任务未完成。")
            if decision.kind == "final":
                status = "tool_error" if failures else ("success" if saved else "incomplete")
                answer = decision.final_answer or ""
                if status != "success":
                    detail = "；".join(f"{name}：{error}" for name, error in failures.items()) if failures else "尚未成功保存学习卡片"
                    answer = f"运行状态：任务未确认完成；{detail}。模型答复：{answer}"
                return finish(status, answer)

            call = decision.tool_call
            assert call is not None
            expected = {"search_notes": {"query"}, "read_note": {"note_id"}, "save_report": {"title", "content"}}[call.name]
            args = call.arguments
            if set(args) != expected or any(not isinstance(v, str) or not v.strip() for v in args.values()):
                result.invalid_schema_count += 1
                event("invalid_schema", turn=result.turns)
                return finish("invalid_schema", "工具参数格式无效，任务未完成。")
            fingerprint = json.dumps(call.model_dump(), ensure_ascii=False, sort_keys=True)
            # 预留完整观察的空间，避免写入完成后才发现上下文放不下结果。
            if len(context) + len(f"工具调用：{fingerprint}\n工具结果：\n") + MAX_TOOL_RESULT_CHARS > MAX_CONTEXT_CHARS:
                return finish("context_limit", "工具调用超过上下文长度限制，未执行。")
            repeated[fingerprint] = repeated.get(fingerprint, 0) + 1
            if repeated[fingerprint] > MAX_REPEATED_CALLS:
                return finish("loop_abort", "检测到重复工具调用，任务已停止。")
            if result.tool_calls >= MAX_TOOL_CALLS:
                return finish("tool_call_limit", "工具调用次数达到上限，任务未完成。")
            result.tool_calls += 1
            started = time.monotonic()
            if process is None:
                ctx = multiprocessing.get_context("fork")
                parent, child = ctx.Pipe()
                process = ctx.Process(target=_worker, args=(child, tools), daemon=True)
                process.start()
                child.close()
            try:
                parent.send(call.model_dump())
                if parent.poll(tool_timeout):
                    observation = parent.recv()
                else:
                    process.kill()
                    process.join()
                    parent.close()
                    process = parent = None
                    if isinstance(tools, NoteTools):
                        tools.cleanup()
                    error = "工具调用超时"
                    if call.name == "save_report":
                        error += "，保存结果可能已提交，请检查 workspace"
                    observation = {"ok": False, "error": error}
            except (EOFError, BrokenPipeError, OSError):
                if process.is_alive():
                    process.kill()
                process.join()
                parent.close()
                process = parent = None
                observation = {"ok": False, "error": "工具执行器异常退出"}
            if observation["ok"]:
                failures.pop(call.name, None)
            else:
                failures[call.name] = observation["error"]
            saved |= call.name == "save_report" and observation["ok"]
            event("tool_result", name=call.name, ok=observation["ok"], duration_ms=round((time.monotonic() - started) * 1000, 2), result_chars=len(json.dumps(observation, ensure_ascii=False)))
            addition = f"工具调用：{fingerprint}\n工具结果：{json.dumps(observation, ensure_ascii=False)}\n"
            if len(context) + len(addition) > MAX_CONTEXT_CHARS:
                return finish("context_limit", "上下文长度达到上限，任务未完成。")
            context += addition
        return finish("turn_limit", "模型轮次达到上限，任务未完成。")
    finally:
        if process is not None:
            if process.is_alive():
                process.kill()
            process.join()
        if parent is not None:
            parent.close()
