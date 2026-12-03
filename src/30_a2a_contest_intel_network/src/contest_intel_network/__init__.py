"""协会比赛情报 Agent 网络：Coordinator 通过 A2A 协议协调比赛发现服务和技术准备服务。"""

from .auth import Claims, issue_token, verify_token
from .client import A2AClient, A2AError, RetryPolicy
from .coordinator import Coordinator, CoordinatorReport, Step, StepError
from .transport import InProcessTransport

__all__ = [
    "A2AClient",
    "A2AError",
    "Claims",
    "Coordinator",
    "CoordinatorReport",
    "InProcessTransport",
    "RetryPolicy",
    "Step",
    "StepError",
    "issue_token",
    "verify_token",
]
