"""复用第 7 课的业务规则，并为 MCP 调用提供草案与发布流程。"""

from collections.abc import Callable
from functools import partial
from threading import Lock
from typing import Any, Literal

from anyio import to_thread
from association_toolkit import JsonLogger, MemoryStore, StaticApprover, Toolkit, ToolOutcome, build_tools


class ClubService:
    """让应用层管理审批与幂等，将同步工具包移出 MCP 事件循环。"""

    def __init__(self, toolkit: Toolkit | None = None) -> None:
        self._toolkit = toolkit if toolkit is not None else Toolkit(
            build_tools(drafts=MemoryStore()),
            approver=StaticApprover("pending"),
            logger=JsonLogger(),
            idempotency=MemoryStore(),
        )
        self._write_lock = Lock()

    async def call(self, name: str, args: dict[str, Any], *, idempotency_key: str | None = None) -> ToolOutcome:
        """执行已获准的应用操作。发布和草案的幂等键使用独立命名空间。"""
        if name == "publish_event":
            # 固定的活动键使重试复用同一次审批或发布结果。
            idempotency_key = f"publish:{args['event_id']}"
        elif name == "create_event_draft" and idempotency_key:
            idempotency_key = f"draft:{idempotency_key}"

        call = partial(self._toolkit.call, name, args, idempotency_key=idempotency_key)
        if self._toolkit.tools[name].mutating:
            return await to_thread.run_sync(self._write, call)
        return await to_thread.run_sync(call)

    async def resolve_publish_approval(
        self, approval_id: str, decision: Literal["approved", "rejected"], *, actor: str,
    ) -> ToolOutcome:
        """受信任宿主处理审批的入口，由宿主校验审批人的身份。"""
        resolve = partial(self._toolkit.resolve_approval, approval_id, decision=decision, actor=actor)
        return await to_thread.run_sync(self._write, resolve)

    def _write(self, call: Callable[[], ToolOutcome]) -> ToolOutcome:
        # 幂等键的查询与占用必须串行，避免两个并发请求各自创建审批。
        with self._write_lock:
            return call()
