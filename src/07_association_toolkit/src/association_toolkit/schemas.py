"""工具参数与结果的 Pydantic 模型。

所有进入工具系统的数据都先经过这里的模型校验：多余字段、类型错误、越界取值在
到达业务代码之前就被拒绝。参数模型统一 ``extra="forbid"``，避免模型幻觉出的参数
被静默忽略；``frozen=True`` 让校验后的参数不可被中途修改，日志与执行看到的永远是
同一份数据。
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
)

# ---------------------------------------------------------------- 公共类型


def _normalize_code(value: object) -> object:
    """编号清洗：字符串先去首尾空白并转大写，再交给 pattern 校验。非字符串原样返回，由类型校验报错。"""
    return value.strip().upper() if isinstance(value, str) else value


# 去掉首尾空白后 1–80 字的短文本：查询词、活动标题、议程条目
ShortText = Annotated[str, StringConstraints(min_length=1, max_length=80)]

# 会议室编号：形如 A201；输入 " a201 " 会被清洗成 "A201"。
# 注意 Annotated 的顺序：BeforeValidator 写在 StringConstraints 之后，才会先于 pattern 执行；
# 写在前面的话 pattern 会先校验原始小写字符串而失败。JSON Schema 仍保留 pattern。
RoomId = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Z]\d{3}$"),
    BeforeValidator(_normalize_code),
]

# 活动编号：由 create_event_draft 生成，格式为 evt_ + 12 位十六进制
EventId = Annotated[str, StringConstraints(pattern=r"^evt_[0-9a-f]{12}$")]


class ArgsModel(BaseModel):
    """参数模型的公共配置。

    ``extra="forbid"``：多出来的字段直接报错，而不是悄悄丢掉——模型把参数名传错时
    应立刻暴露。``str_strip_whitespace``：先去掉字符串首尾空白，再校验长度和格式。
    """

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class ResultModel(BaseModel):
    """工具结果同样建模，便于整体转成 JSON 写日志、返回给调用方。"""

    model_config = ConfigDict(frozen=True)


# ---------------------------------------------------------------- search_docs


class SearchDocsArgs(ArgsModel):
    """search_docs 参数：搜索词 + 返回条数上限。"""

    query: ShortText = Field(description="搜索词，多个词用空格分隔；中英文均可")
    limit: int = Field(default=5, ge=1, le=20, description="最多返回的文档数")


class DocHit(ResultModel):
    """命中的文档及其得分。matched_terms 记录命中了哪些词，便于人工核对排序依据。"""

    doc_id: str
    title: str
    snippet: str
    tags: list[str]
    score: int
    matched_terms: list[str]


class SearchDocsResult(ResultModel):
    query: str
    hits: list[DocHit]


# ---------------------------------------------------------------- get_room


class GetRoomArgs(ArgsModel):
    """get_room 参数：仅会议室编号。"""

    room_id: RoomId


class RoomInfo(ResultModel):
    room_id: str
    name: str
    capacity: int
    hourly_rate_yuan: int
    available: bool
    features: list[str]


class GetRoomResult(ResultModel):
    room: RoomInfo


# ---------------------------------------------------------------- estimate_budget


class EstimateBudgetArgs(ArgsModel):
    """estimate_budget 参数。

    duration_hours 限定为 0.5 的整数倍：既覆盖"两个半小时"这类常见时长，又避免
    1.333 这种无法与小时费率对齐的取值。room_id 可省略，省略时按标准会议室费率估算。
    """

    attendees: int = Field(ge=1, le=2000, description="预计人数")
    duration_hours: float = Field(gt=0, le=24, multiple_of=0.5, description="活动时长（小时）")
    room_id: RoomId | None = Field(default=None, description="会议室编号；省略则按标准费率")


class EstimateBudgetResult(ResultModel):
    """预算估算结果。金额均为整数元；应急预留向上取整，宁可多留不可少留。"""

    attendees: int
    duration_hours: float
    room_id: str | None
    breakdown_yuan: dict[str, int]
    total_yuan: int
    per_person_yuan: int


# ---------------------------------------------------------------- create_event_draft


class CreateEventDraftArgs(ArgsModel):
    """create_event_draft 参数。

    start_at 必须带时区（AwareDatetime）：服务器与本地时区不同时，"14:00"会产生歧义。
    容量、档期是否满足属于业务规则，由工具处理器判断并以 ToolError 返回，不放在这里。
    """

    title: ShortText
    room_id: RoomId
    start_at: AwareDatetime
    duration_hours: float = Field(gt=0, le=24, multiple_of=0.5)
    attendees: int = Field(ge=1, le=2000)
    budget_cap_yuan: int | None = Field(default=None, ge=0, description="预算上限；省略则不做比较")
    agenda: list[ShortText] = Field(default_factory=list, max_length=20)
    notes: str = Field(default="", max_length=500)


class CreateEventDraftResult(ResultModel):
    event_id: str
    title: str
    room_id: str
    start_at: datetime
    duration_hours: float
    attendees: int
    estimated_total_yuan: int
    budget_cap_yuan: int | None
    within_budget: bool | None
    status: Literal["draft"]


# ---------------------------------------------------------------- publish_event


class PublishEventArgs(ArgsModel):
    """publish_event 参数：要发布的活动编号。"""

    event_id: EventId


class PublishEventResult(ResultModel):
    """发布结果。channel 固定为 simulated：示例只改本地状态，不发送真实通知。"""

    event_id: str
    title: str
    status: Literal["published"]
    published_at: datetime
    approval_id: str
    channel: Literal["simulated"]


# ---------------------------------------------------------------- 调用结果


class ToolErrorInfo(ResultModel):
    """返回给调用方的错误信息。

    ``code`` 供程序分支处理，``message`` 面向人或模型。``retryable`` 告诉调用方这个错误
    是否值得用相同参数再试一次：超时等瞬时错误为 True；参数错误、业务规则不满足为 False。
    """

    code: str
    message: str
    retryable: bool = False
    details: list[dict[str, JsonValue]] | None = None


class ToolOutcome(ResultModel):
    """一次工具调用的结果。

    status 含义：
    - ok / replayed：执行成功；replayed 表示命中幂等记录，直接返回上次结果，没有再次执行
    - pending_approval：等待审批，approval_id 可交给 resolve_approval
    - rejected：审批被拒绝，未执行
    - invalid：调用方错误（未知工具、参数校验失败、缺少或误用幂等键）
    - error：业务规则不满足（容量不足、活动不存在、已发布等）或执行超时

    ``attempts`` 是本次 call() 实际执行的次数（含重试）；``trace_id`` 由编排层传入，
    用于把一轮 Agent 交互里的多次调用串起来。
    """

    tool: str
    call_id: str
    status: Literal["ok", "replayed", "pending_approval", "rejected", "invalid", "error"]
    result: dict[str, JsonValue] | None = None
    error: ToolErrorInfo | None = None
    approval_id: str | None = None
    trace_id: str | None = None
    attempts: int = 1
    result_truncated: bool = False
