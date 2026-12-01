"""由调用方决定是否批准本轮写入。"""

from typing import Awaitable, Callable

from .tools import ToolCall

Approver = Callable[[ToolCall], Awaitable[bool]]


async def deny_write(call: ToolCall) -> bool:
    """未接入审批渠道时，所有写入都默认拒绝。"""
    return False
