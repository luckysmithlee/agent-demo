"""Toolkit：所有工具调用的统一入口。

调用链：查工具 → Pydantic 校验 → 幂等检查 → 审批 → 执行（带超时）→ 记录幂等结果。
每一步的成功或失败都写一条 JSON 日志；预期内的失败以 ``ToolOutcome.status`` 返回而不是
抛异常，这样 Agent 循环拿到的是结构化结果，可以据此修正参数后重试。

写操作的幂等记录在执行前就被占为 ``in_progress``：万一执行超时、处理器仍在后台运行，
后来的重试会看到 in_progress 而不是再次执行，避免双写；处理器结束后由回调把结果落回记录。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from types import MappingProxyType
from typing import Any, Literal

from pydantic import BaseModel

from .approval import ApprovalRequest, Approver
from .jsonlog import JsonLogger, utc_now
from .schemas import ToolErrorInfo, ToolOutcome
from .storage import Store
from .tools import IdGenerator, Tool, ToolContext, ToolError, ToolValidationError, default_new_id

# 幂等键字符集与 Stripe 的 Idempotency-Key 约束相近：字母数字开头，允许 _ - . :，最长 128
_IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-.:]{0,127}$")

# 单次 call() 允许的最大尝试次数（含首次）。上限写死在 Toolkit 里，调用方只能往下调
MAX_ATTEMPTS = 5
# 结果序列化后的字符上限，超出则截断成预览，防止撑爆模型上下文和日志
DEFAULT_MAX_RESULT_CHARS = 4000
# 截断时保留的预览字符数
PREVIEW_CHARS = 500

CallStatus = Literal["ok", "replayed", "pending_approval", "rejected", "invalid", "error"]


def request_fingerprint(tool: str, args_json: Mapping[str, Any]) -> str:
    """把"工具名 + 已校验参数"哈希成指纹，用于判断同一幂等键是否对应同一请求。

    ``sort_keys`` 让参数顺序不同也算同一请求；``args_json`` 已是 JSON 视图，datetime
    等类型已转成字符串，因此指纹在跨进程重启后仍然稳定。
    """
    canonical = json.dumps({"tool": tool, "args": args_json}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def limit_result(result: Mapping[str, Any], max_chars: int) -> tuple[dict[str, Any], bool]:
    """结果 JSON 超过 ``max_chars`` 时截断成预览，返回 (交付的结果, 是否截断)。

    预览保留开头一段序列化文本并标注原长度，让模型知道结果不完整，应缩小范围重新查询
    （例如减小 limit）。完整结果不会写入日志，避免单条日志过大。

    预览里的引号在再次序列化时会被转义成 ``\\"``，所以按"包装后整体长度"收缩预览，
    而不是按预览字符数：保证交给调用方的结果序列化后不超过 ``max_chars``。
    """
    text = json.dumps(result, ensure_ascii=False, default=str)
    if len(text) <= max_chars:
        return dict(result), False
    preview_len = min(PREVIEW_CHARS, max_chars)
    while True:
        wrapper: dict[str, Any] = {
            "truncated": True, "total_chars": len(text), "preview": text[:preview_len] + "…",
        }
        overflow = len(json.dumps(wrapper, ensure_ascii=False)) - max_chars
        if overflow <= 0 or preview_len <= 0:
            return wrapper, True
        # 多减 8 个字符留余量，通常一两次迭代就能收敛
        preview_len = max(0, preview_len - overflow - 8)


class UnknownApprovalError(ValueError):
    """resolve_approval 收到未知的 approval_id：申请不存在，或已经处理过。"""


@dataclass(frozen=True)
class PendingApproval:
    """一条等待处理的审批申请，以及批准后恢复执行所需的全部信息。"""

    approval_id: str
    tool: Tool
    args: BaseModel
    fingerprint: str
    idempotency_key: str | None
    request: ApprovalRequest

    def describe(self) -> dict[str, Any]:
        """给界面展示用的摘要，不暴露内部对象；approval_id 供 resolve_approval 使用。"""
        return {
            "approval_id": self.approval_id,
            "tool": self.tool.name,
            "summary": self.request.summary,
            "idempotency_key": self.idempotency_key,
            "args": self.request.args,
        }


class Toolkit:
    """按统一流程执行工具，并强制四道约束：参数校验、幂等键、审批、超时。"""

    def __init__(
        self,
        tools: Iterable[Tool] | Mapping[str, Tool],
        *,
        approver: Approver,
        logger: JsonLogger,
        idempotency: Store,
        clock: Callable[[], datetime] = utc_now,
        new_id: IdGenerator = default_new_id,
        max_result_chars: int = DEFAULT_MAX_RESULT_CHARS,
        retry_backoff_s: float = 0.0,
    ) -> None:
        if max_result_chars < 100:
            raise ValueError("max_result_chars 至少为 100，否则连预览都放不下")
        if retry_backoff_s < 0:
            raise ValueError("retry_backoff_s 不能为负数")
        # 既接受 build_tools() 返回的字典，也接受 Tool 列表
        items = tools.values() if isinstance(tools, Mapping) else tools
        self._tools: dict[str, Tool] = {tool.name: tool for tool in items}
        self._approver = approver
        self._logger = logger
        self._idempotency = idempotency
        self._clock = clock
        self._new_id = new_id
        self._max_result_chars = max_result_chars
        self._retry_backoff_s = retry_backoff_s
        # 挂起的审批只保存在进程内；跨重启恢复审批是后续扩展点（见设计文档）
        self._pending: dict[str, PendingApproval] = {}

    # ------------------------------------------------------------ 查询接口

    @property
    def tools(self) -> Mapping[str, Tool]:
        return MappingProxyType(self._tools)

    def specs(self) -> dict[str, dict[str, Any]]:
        """全部工具的 JSON 描述，可直接交给 function calling 的模型或前端渲染。"""
        return {name: tool.spec() for name, tool in self._tools.items()}

    def pending_approvals(self) -> list[dict[str, Any]]:
        """当前挂起的审批申请，按创建顺序排列。"""
        return [pending.describe() for pending in self._pending.values()]

    # ------------------------------------------------------------ 调用入口

    def call(
        self,
        name: str,
        args: Mapping[str, Any] | None = None,
        *,
        idempotency_key: str | None = None,
        trace_id: str | None = None,
        max_attempts: int = 1,
    ) -> ToolOutcome:
        """执行一次工具调用，必要时按 ``max_attempts`` 重试可重试的错误。

        预期内的失败（参数错误、缺幂等键、审批拒绝、业务规则不满足、超时）都以 ``status``
        返回；未知异常照常抛出，避免把程序错误伪装成"工具失败"。

        ``max_attempts`` 含首次执行，范围 1–5。只有 ``error.retryable=True`` 才会重试——
        目前只有只读工具的超时；写操作超时后结果未知，不能自动重试，应稍后用同一幂等键
        再调用以取回结果。``trace_id`` 由编排层生成，用来串起一轮 Agent 交互里的多次调用。
        """
        if not 1 <= max_attempts <= MAX_ATTEMPTS:
            raise ValueError(f"max_attempts 必须在 1–{MAX_ATTEMPTS} 之间")
        attempt = 0
        while True:
            attempt += 1
            outcome = self._call_once(
                name, args, idempotency_key=idempotency_key, trace_id=trace_id, attempt=attempt,
            )
            retryable = outcome.status == "error" and outcome.error.retryable
            if not retryable or attempt >= max_attempts:
                return outcome.model_copy(update={"attempts": attempt})
            self._logger.log(
                "tool.retry", call_id=outcome.call_id, tool=name, attempt=attempt,
                next_attempt=attempt + 1, trace_id=trace_id, error=outcome.error.model_dump(),
            )
            if self._retry_backoff_s:
                time.sleep(self._retry_backoff_s * attempt)

    def resolve_approval(
        self,
        approval_id: str,
        decision: Literal["approved", "rejected"],
        *,
        actor: str,
        trace_id: str | None = None,
    ) -> ToolOutcome:
        """处理一条挂起的审批：批准则执行原请求，拒绝则丢弃申请并释放幂等键。

        每条申请只能处理一次，重复处理抛 ``UnknownApprovalError``——这是编排层的调用
        错误，不属于工具调用结果。``actor`` 记录谁做的决定，写入日志以便审计。
        """
        if decision not in ("approved", "rejected"):
            raise ValueError("decision 只能是 approved 或 rejected")
        pending = self._pending.pop(approval_id, None)
        if pending is None:
            raise UnknownApprovalError(f"审批 {approval_id} 不存在或已处理")

        call_id = self._new_id("call")
        started = time.perf_counter()
        self._logger.log(
            "approval.decided", call_id=call_id, tool=pending.tool.name,
            approval_id=approval_id, decision=decision, decided_by=actor,
            summary=pending.request.summary, trace_id=trace_id,
        )
        if decision == "rejected":
            if pending.idempotency_key is not None:
                self._idempotency.delete(pending.idempotency_key)
            outcome = ToolOutcome(
                tool=pending.tool.name, call_id=call_id, status="rejected",
                approval_id=approval_id, trace_id=trace_id,
            )
            truncated = False
        else:
            status, result, error, truncated = self._run(
                pending.tool, pending.args, call_id=call_id, approval_id=approval_id,
                idempotency_key=pending.idempotency_key, fingerprint=pending.fingerprint,
                trace_id=trace_id, attempt=1,
            )
            outcome = ToolOutcome(
                tool=pending.tool.name, call_id=call_id, status=status, result=result,
                error=error, approval_id=approval_id, trace_id=trace_id,
                result_truncated=truncated,
            )
        self._log_call(
            call_id=call_id, tool=pending.tool.name, status=outcome.status,
            args=pending.args.model_dump(mode="json"), result=outcome.result,
            error=outcome.error, approval_id=approval_id,
            idempotency_key=pending.idempotency_key, trace_id=trace_id, attempt=1,
            result_truncated=truncated, started=started,
        )
        return outcome

    # ------------------------------------------------------------ 内部步骤

    def _call_once(
        self,
        name: str,
        args: Mapping[str, Any] | None,
        *,
        idempotency_key: str | None,
        trace_id: str | None,
        attempt: int,
    ) -> ToolOutcome:
        """一次完整尝试：查工具 → 校验 → 幂等 → 审批 → 执行 → 记录。"""
        raw_args = dict(args or {})
        call_id = self._new_id("call")
        started = time.perf_counter()

        def finish(
            status: CallStatus,
            *,
            args_json: Mapping[str, Any],
            result: dict[str, Any] | None = None,
            error: ToolErrorInfo | None = None,
            approval_id: str | None = None,
            truncated: bool = False,
        ) -> ToolOutcome:
            outcome = ToolOutcome(
                tool=name, call_id=call_id, status=status, result=result, error=error,
                approval_id=approval_id, trace_id=trace_id, result_truncated=truncated,
            )
            self._log_call(
                call_id=call_id, tool=name, status=status, args=dict(args_json), result=result,
                error=error, approval_id=approval_id, idempotency_key=idempotency_key,
                trace_id=trace_id, attempt=attempt, result_truncated=truncated, started=started,
            )
            return outcome

        # 1. 查工具
        tool = self._tools.get(name)
        if tool is None:
            return finish(
                "invalid", args_json=raw_args,
                error=ToolErrorInfo(code="unknown_tool", message=f"未注册的工具：{name}"),
            )

        # 2. 参数校验。放在幂等检查之前：非法参数不应占用或命中任何幂等记录
        try:
            parsed = tool.parse(raw_args)
        except ToolValidationError as exc:
            return finish(
                "invalid", args_json=raw_args,
                error=ToolErrorInfo(
                    code="validation", message=f"{name} 参数校验失败", details=exc.details,
                ),
            )
        args_json = parsed.model_dump(mode="json")
        fingerprint = request_fingerprint(name, args_json)

        # 3. 写操作必须带幂等键；同一键 + 同一请求直接返回上次结果，不再执行
        if tool.mutating:
            if idempotency_key is None:
                return finish(
                    "invalid", args_json=args_json,
                    error=ToolErrorInfo(
                        code="missing_idempotency_key",
                        message=f"{name} 是写操作，必须提供 idempotency_key",
                    ),
                )
            if not _IDEMPOTENCY_KEY_RE.match(idempotency_key):
                return finish(
                    "invalid", args_json=args_json,
                    error=ToolErrorInfo(
                        code="invalid_idempotency_key",
                        message="幂等键须为 1–128 位字母、数字或 _ - . :，且以字母或数字开头",
                    ),
                )
            existing = self._idempotency.get(idempotency_key)
            if existing is not None:
                if existing.get("fingerprint") != fingerprint:
                    return finish(
                        "invalid", args_json=args_json,
                        error=ToolErrorInfo(
                            code="idempotency_conflict",
                            message="幂等键已用于另一个请求，请换新的键",
                        ),
                    )
                state = existing.get("state")
                if state == "completed":
                    return finish(
                        "replayed", args_json=args_json,
                        result=existing.get("result"), approval_id=existing.get("approval_id"),
                    )
                if state == "pending":
                    # 同一申请仍在等待审批
                    return finish(
                        "pending_approval", args_json=args_json, approval_id=existing.get("approval_id"),
                    )
                # state == "in_progress"：上一次执行超时或仍在进行，结果未知，不能再执行一次
                return finish(
                    "error", args_json=args_json,
                    error=ToolErrorInfo(
                        code="in_progress",
                        message="上一次请求仍在执行或结果未知，请稍后用同一幂等键重试",
                    ),
                )

        # 4. 需审批的工具先问审批人；拒绝则到此为止，挂起则登记申请
        approval_id: str | None = None
        if tool.requires_approval:
            request = ApprovalRequest(
                call_id=call_id, tool=name, args=args_json,
                summary=tool.summary(parsed), idempotency_key=idempotency_key,
            )
            self._logger.log(
                "approval.requested", call_id=call_id, tool=name,
                summary=request.summary, idempotency_key=idempotency_key, trace_id=trace_id,
            )
            decision = self._approver.decide(request)
            if decision not in ("approved", "rejected", "pending"):
                raise TypeError(f"审批人返回了非法决定：{decision!r}")
            self._logger.log(
                "approval.decided", call_id=call_id, tool=name, decision=decision,
                decided_by=type(self._approver).__name__, trace_id=trace_id,
            )
            if decision == "rejected":
                return finish("rejected", args_json=args_json)
            if decision == "pending":
                approval_id = self._new_id("apr")
                self._pending[approval_id] = PendingApproval(
                    approval_id=approval_id,
                    tool=tool, args=parsed, fingerprint=fingerprint,
                    idempotency_key=idempotency_key, request=request,
                )
                # 先占住幂等键：同一请求重试时返回同一个 approval_id，而不是再开一条申请
                self._idempotency.set(
                    idempotency_key,
                    {
                        "tool": name, "fingerprint": fingerprint, "state": "pending",
                        "approval_id": approval_id, "created_at": self._clock().isoformat(),
                    },
                )
                return finish("pending_approval", args_json=args_json, approval_id=approval_id)
            approval_id = self._new_id("apr")

        # 5. 执行并记录
        status, result, error, truncated = self._run(
            tool, parsed, call_id=call_id, approval_id=approval_id,
            idempotency_key=idempotency_key, fingerprint=fingerprint,
            trace_id=trace_id, attempt=attempt,
        )
        return finish(
            status, args_json=args_json, result=result, error=error,
            approval_id=approval_id, truncated=truncated,
        )

    def _submit(
        self, tool: Tool, parsed: BaseModel, *, call_id: str, approval_id: str | None,
        idempotency_key: str | None,
    ) -> Future:
        """把处理器提交到独立线程，返回 Future 供带超时地取结果。

        每次调用一个单线程池并立即 ``shutdown(wait=False)``：正在跑的任务会继续执行
        （超时后仍能由回调落结果），又不会占住共享池。线程无法被强制终止，CPU 密集的
        死循环会一直占着这个线程——真实服务里应改用子进程或可取消的 async 调用。
        """
        context = ToolContext(
            call_id=call_id, approval_id=approval_id, idempotency_key=idempotency_key,
            executed_at=self._clock(),
        )
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"tool-{tool.name}")
        future = pool.submit(tool.handler, parsed, context)
        pool.shutdown(wait=False)
        return future

    def _run(
        self,
        tool: Tool,
        parsed: BaseModel,
        *,
        call_id: str,
        approval_id: str | None,
        idempotency_key: str | None,
        fingerprint: str,
        trace_id: str | None,
        attempt: int,
    ) -> tuple[CallStatus, dict[str, Any] | None, ToolErrorInfo | None, bool]:
        """执行处理器并落幂等记录，返回 (status, result, error, truncated)。"""
        claimed = False
        if idempotency_key is not None:
            # 先占住幂等键再执行：超时后处理器可能仍在跑，重试看到 in_progress 就不会再执行
            self._idempotency.set(
                idempotency_key,
                {
                    "tool": tool.name, "fingerprint": fingerprint, "state": "in_progress",
                    "call_id": call_id, "approval_id": approval_id,
                    "started_at": self._clock().isoformat(),
                },
            )
            claimed = True
        try:
            future = self._submit(
                tool, parsed, call_id=call_id, approval_id=approval_id, idempotency_key=idempotency_key,
            )
            result_model = future.result(timeout=tool.timeout_s)
        except FutureTimeoutError:
            error = ToolErrorInfo(
                code="timeout", message=f"{tool.name} 超过 {tool.timeout_s:g} 秒未返回",
                # 只读工具重试是安全的；写操作结果未知，必须等后台收尾后用同一键取回结果
                retryable=not claimed,
            )
            if claimed:
                future.add_done_callback(partial(
                    self._settle_late, key=idempotency_key, tool=tool, fingerprint=fingerprint,
                    approval_id=approval_id, trace_id=trace_id,
                ))
            return "error", None, error, False
        except ToolError as exc:
            # 处理器承诺抛 ToolError 前未改状态，因此释放幂等键，允许修正后重试
            if claimed:
                self._idempotency.delete(idempotency_key)
            return "error", None, ToolErrorInfo(
                code=exc.code, message=exc.message, retryable=exc.retryable and not claimed,
            ), False
        result, truncated = limit_result(result_model.model_dump(mode="json"), self._max_result_chars)
        if claimed:
            self._idempotency.set(
                idempotency_key,
                {
                    "tool": tool.name, "fingerprint": fingerprint, "state": "completed",
                    "result": result, "approval_id": approval_id,
                    "completed_at": self._clock().isoformat(),
                },
            )
        return "ok", result, None, truncated

    def _settle_late(
        self,
        future: Future,
        *,
        key: str,
        tool: Tool,
        fingerprint: str,
        approval_id: str | None,
        trace_id: str | None,
    ) -> None:
        """超时后的后台收尾：处理器最终结束时，把结果落回幂等记录，供稍后同一键重试时 replay。

        在工作线程里执行；只在记录仍为 in_progress 时改写，避免覆盖期间已被删除或改动的记录。
        """
        try:
            result_model = future.result()
        except CancelledError:
            self._idempotency.delete(key)  # 任务根本没开始
            return
        except ToolError as exc:
            self._release_if_in_progress(key)
            self._logger.log(
                "tool.late_error", tool=tool.name, idempotency_key=key, trace_id=trace_id,
                error=ToolErrorInfo(code=exc.code, message=exc.message).model_dump(),
            )
            return
        except Exception as exc:  # noqa: BLE001 - 后台收尾的异常不能悄悄丢掉，必须进日志
            self._release_if_in_progress(key)
            self._logger.log(
                "tool.late_error", tool=tool.name, idempotency_key=key, trace_id=trace_id,
                error={"code": "internal", "message": str(exc)},
            )
            return
        current = self._idempotency.get(key)
        if current is None or current.get("state") != "in_progress":
            return
        result, truncated = limit_result(result_model.model_dump(mode="json"), self._max_result_chars)
        self._idempotency.set(
            key,
            {
                "tool": tool.name, "fingerprint": fingerprint, "state": "completed",
                "result": result, "approval_id": approval_id,
                "completed_at": self._clock().isoformat(),
            },
        )
        self._logger.log(
            "tool.late_completion", tool=tool.name, idempotency_key=key, trace_id=trace_id,
            result_truncated=truncated,
        )

    def _release_if_in_progress(self, key: str) -> None:
        current = self._idempotency.get(key)
        if current is not None and current.get("state") == "in_progress":
            self._idempotency.delete(key)

    def _log_call(
        self,
        *,
        call_id: str,
        tool: str,
        status: CallStatus,
        args: Mapping[str, Any],
        result: Mapping[str, Any] | None,
        error: ToolErrorInfo | None,
        approval_id: str | None,
        idempotency_key: str | None,
        trace_id: str | None,
        attempt: int,
        result_truncated: bool,
        started: float,
    ) -> None:
        """每次尝试恰好写一条 tool.call 记录，无论成功、拒绝还是失败。"""
        self._logger.log(
            "tool.call",
            call_id=call_id,
            trace_id=trace_id,
            tool=tool,
            status=status,
            attempt=attempt,
            args=args,
            result=result,
            error=error.model_dump() if error is not None else None,
            result_truncated=result_truncated,
            approval_id=approval_id,
            idempotency_key=idempotency_key,
            duration_ms=round((time.perf_counter() - started) * 1000, 3),
        )
