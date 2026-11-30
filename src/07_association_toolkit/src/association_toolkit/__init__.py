"""协会工具包：用 Pydantic 参数、JSON 日志、幂等键和审批门禁包装五个工具。

用法：
    from association_toolkit import (
        JsonLogger, MemoryStore, StaticApprover, Toolkit, build_tools,
    )

    toolkit = Toolkit(
        build_tools(drafts=MemoryStore()),
        approver=StaticApprover("pending"),
        logger=JsonLogger(),
        idempotency=MemoryStore(),
    )
    outcome = toolkit.call("get_room", {"room_id": "A201"})
    print(outcome.status, outcome.result)

前四个工具（search_docs / get_room / estimate_budget / create_event_draft）自动执行；
publish_event 必须经过审批。所有写操作都要带 idempotency_key。
"""

from .approval import (
    ApprovalDecision,
    ApprovalRequest,
    Approver,
    ConsoleApprover,
    ScriptedApprover,
    StaticApprover,
)
from .jsonlog import JsonLogger, read_jsonl, utc_now
from .schemas import (
    ArgsModel,
    CreateEventDraftArgs,
    CreateEventDraftResult,
    EstimateBudgetArgs,
    EstimateBudgetResult,
    GetRoomArgs,
    GetRoomResult,
    PublishEventArgs,
    PublishEventResult,
    ResultModel,
    SearchDocsArgs,
    SearchDocsResult,
    ToolErrorInfo,
    ToolOutcome,
)
from .storage import JsonFileStore, MemoryStore, Store
from .toolkit import (
    MAX_ATTEMPTS,
    PendingApproval,
    Toolkit,
    UnknownApprovalError,
    limit_result,
    request_fingerprint,
)
from .tools import (
    CounterIds,
    Tool,
    ToolContext,
    ToolError,
    ToolValidationError,
    build_tools,
    default_new_id,
)

__all__ = [
    "ApprovalDecision",
    "ApprovalRequest",
    "Approver",
    "ArgsModel",
    "ConsoleApprover",
    "CounterIds",
    "CreateEventDraftArgs",
    "CreateEventDraftResult",
    "EstimateBudgetArgs",
    "EstimateBudgetResult",
    "GetRoomArgs",
    "GetRoomResult",
    "JsonFileStore",
    "JsonLogger",
    "MAX_ATTEMPTS",
    "MemoryStore",
    "PendingApproval",
    "PublishEventArgs",
    "PublishEventResult",
    "ResultModel",
    "ScriptedApprover",
    "SearchDocsArgs",
    "SearchDocsResult",
    "StaticApprover",
    "Store",
    "Tool",
    "ToolContext",
    "ToolError",
    "ToolErrorInfo",
    "ToolOutcome",
    "ToolValidationError",
    "Toolkit",
    "UnknownApprovalError",
    "build_tools",
    "default_new_id",
    "limit_result",
    "read_jsonl",
    "request_fingerprint",
    "utc_now",
]
