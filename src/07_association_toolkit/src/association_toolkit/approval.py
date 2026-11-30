"""审批策略：决定需要审批的工具调用是放行、拒绝还是稍后处理。

审批由 ``Approver.decide()`` 在工具执行前给出，Toolkit 不允许任何 ``requires_approval``
的工具绕过这一步。三态决定的原因：真实流程里审批人往往不在现场，Agent 应当把申请挂起、
把 approval_id 交还给上游，等人处理后再调用 ``resolve_approval``，而不是阻塞等待。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

ApprovalDecision = Literal["approved", "rejected", "pending"]


@dataclass(frozen=True)
class ApprovalRequest:
    """提交给审批人的信息。

    ``summary`` 是面向人的一句话摘要，由各工具的 summarizer 生成；``args`` 是已校验
    参数的 JSON 视图，供审批界面展示细节。两者都来自校验后的数据，不含原始输入。
    """

    call_id: str
    tool: str
    args: dict[str, Any]
    summary: str
    idempotency_key: str | None = None


class Approver(Protocol):
    """任何 ``decide(request) -> ApprovalDecision`` 的对象都可以作为审批人注入。"""

    def decide(self, request: ApprovalRequest) -> ApprovalDecision: ...


class StaticApprover:
    """固定返回同一决定。``StaticApprover("pending")`` 把所有申请挂起，等待稍后处理。"""

    def __init__(self, decision: ApprovalDecision) -> None:
        self._decision = decision

    def decide(self, request: ApprovalRequest) -> ApprovalDecision:
        return self._decision


class ScriptedApprover:
    """按顺序返回预设决定，并记录收到的每个申请；用于测试和离线评测。

    预设决定用尽后再被调用会抛 RuntimeError：宁可让测试失败，也不要悄悄落到某个
    默认分支，否则"只审批了一次"这类断言就失去意义。
    """

    def __init__(self, decisions: Sequence[ApprovalDecision] = ()) -> None:
        self._decisions = list(decisions)
        self.requests: list[ApprovalRequest] = []

    @property
    def consulted(self) -> int:
        """被咨询的次数；用于断言只读工具没有触发审批。"""
        return len(self.requests)

    def decide(self, request: ApprovalRequest) -> ApprovalDecision:
        self.requests.append(request)
        if not self._decisions:
            raise RuntimeError("ScriptedApprover 没有剩余的预设决定")
        return self._decisions.pop(0)


@dataclass
class ConsoleApprover:
    """在终端询问审批人：y 批准、n 拒绝、其他输入（如 p）视为稍后处理。

    只适合本地演示；``input`` 会阻塞当前线程，不能放进服务端请求路径。
    """

    prompt: str = "批准 [y] / 拒绝 [n] / 稍后 [p]："
    history: list[tuple[str, ApprovalDecision]] = field(default_factory=list)

    def decide(self, request: ApprovalRequest) -> ApprovalDecision:
        print(f"\n需要审批：{request.summary}")
        answer = input(self.prompt).strip().lower()
        decision: ApprovalDecision = {"y": "approved", "n": "rejected"}.get(answer, "pending")
        self.history.append((request.call_id, decision))
        return decision
