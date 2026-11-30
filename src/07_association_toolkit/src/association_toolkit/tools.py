"""五个工具的实现与注册信息。

每个工具 = Pydantic 参数模型 + 处理函数 + 若干策略标记（mutating / requires_approval /
timeout_s）。Toolkit 只看这些标记决定是否要求幂等键、审批以及超时上限，工具本身不写任何
"是否需要审批"的判断，策略集中在一处，新增工具时不容易漏掉。
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from typing import Any

from pydantic import BaseModel, ValidationError

from .data import DOCS, PRICING, ROOMS, Room
from .schemas import (
    CreateEventDraftArgs,
    CreateEventDraftResult,
    DocHit,
    EstimateBudgetArgs,
    EstimateBudgetResult,
    GetRoomArgs,
    GetRoomResult,
    PublishEventArgs,
    PublishEventResult,
    RoomInfo,
    SearchDocsArgs,
    SearchDocsResult,
)
from .storage import Store

# ID 生成器：接收前缀（call / apr / evt），返回全局唯一字符串
IdGenerator = Callable[[str], str]


def default_new_id(prefix: str) -> str:
    """默认 ID 生成器：前缀 + 12 位随机十六进制，例如 evt_3f9a1c0b7d42。"""
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class CounterIds:
    """确定性 ID 生成器（测试与评测用）：每个前缀独立计数，evt_000000000001 是第一个活动。

    各前缀分开计数，call_id 的消耗不会影响 event_id，评测数据因此可以直接写死编号。
    """

    def __init__(self) -> None:
        self._counters: dict[str, int] = {}

    def __call__(self, prefix: str) -> str:
        count = self._counters.get(prefix, 0) + 1
        self._counters[prefix] = count
        return f"{prefix}_{count:012d}"


class ToolError(Exception):
    """业务规则不满足或执行失败：工具无法完成调用，但这不是程序错误。

    处理器抛出它之前必须没有改动任何状态，Toolkit 依赖这一约定决定是否释放幂等键。
    ``code`` 供调用方分支处理，``message`` 面向人或模型。``retryable=True`` 表示错误是
    瞬时的（如超时），用相同参数再试可能成功；业务规则错误默认不可重试。
    """

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


# 单个工具的默认超时（秒）。本地处理器通常远低于此值；接入外部服务时按需调大
DEFAULT_TIMEOUT_S = 5.0


class ToolValidationError(Exception):
    """Pydantic 校验失败。``details`` 已转成 JSON 友好的列表，可直接写入日志和结果。"""

    def __init__(self, tool: str, exc: ValidationError) -> None:
        super().__init__(f"{tool} 参数校验失败")
        self.tool = tool
        self.details: list[dict[str, Any]] = [
            {
                "field": ".".join(str(part) for part in error["loc"]),
                "type": error["type"],
                "message": error["msg"],
            }
            for error in exc.errors()
        ]


@dataclass(frozen=True)
class ToolContext:
    """处理器执行时可用的运行时信息。approval_id 在未经审批的调用中为 None。"""

    call_id: str
    approval_id: str | None
    idempotency_key: str | None
    executed_at: datetime


@dataclass(frozen=True)
class Tool:
    """一个可被 Agent 调用的工具。

    ``mutating``：会改变状态（创建草案、发布活动），调用时必须带幂等键。
    ``requires_approval``：执行前必须取得审批；它一定同时是 mutating，否则审批无物可守。
    ``timeout_s``：单次执行的时间上限；超时后 Toolkit 返回 code=timeout 的错误。
    ``summarizer``：把已校验参数转成一句话，供审批界面和日志使用。
    """

    name: str
    description: str
    args_model: type[BaseModel]
    handler: Callable[[BaseModel, ToolContext], BaseModel]
    mutating: bool = False
    requires_approval: bool = False
    timeout_s: float = DEFAULT_TIMEOUT_S
    summarizer: Callable[[BaseModel], str] | None = None

    def __post_init__(self) -> None:
        if self.requires_approval and not self.mutating:
            raise ValueError(f"{self.name}: requires_approval 的工具必须同时标记 mutating")
        if self.timeout_s <= 0:
            raise ValueError(f"{self.name}: timeout_s 必须为正数")

    def parse(self, raw_args: Mapping[str, Any]) -> BaseModel:
        """用参数模型校验原始参数；失败时抛 ToolValidationError，而不是让异常散落在各处。"""
        try:
            return self.args_model.model_validate(dict(raw_args))
        except ValidationError as exc:
            raise ToolValidationError(self.name, exc) from exc

    def summary(self, args: BaseModel) -> str:
        if self.summarizer is not None:
            return self.summarizer(args)
        return f"{self.name} {json.dumps(args.model_dump(mode='json'), ensure_ascii=False)}"

    def spec(self) -> dict[str, Any]:
        """工具的 JSON 描述：参数 schema 可直接用于 function calling，策略字段提示调用方遵守约束。"""
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.args_model.model_json_schema(),
            "requires_approval": self.requires_approval,
            "idempotency_key": "required" if self.mutating else "not_required",
            "timeout_s": self.timeout_s,
        }


# ---------------------------------------------------------------- search_docs

_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]+")
_SNIPPET_CHARS = 60


def search_terms(query: str) -> list[tuple[str, int]]:
    """把查询拆成 (词, 权重)。

    英文 / 数字词 2 分，中文整段 3 分。中文没有空格分词，查询"审批流程"无法命中正文里
    单独出现的"审批"，所以长度 ≥ 3 的中文段再补上 2 字滑窗，每个 1 分。重复的词保留最高
    权重，顺序按首次出现排列。
    """
    weights: dict[str, int] = {}
    for token in _TOKEN_RE.findall(query.lower()):
        ascii_word = token[0].isascii()
        weights[token] = max(weights.get(token, 0), 2 if ascii_word else 3)
        if not ascii_word and len(token) >= 3:
            for index in range(len(token) - 1):
                gram = token[index : index + 2]
                weights[gram] = max(weights.get(gram, 0), 1)
    return list(weights.items())


def _search_docs(args: SearchDocsArgs, _ctx: ToolContext) -> SearchDocsResult:
    terms = search_terms(args.query)
    hits: list[DocHit] = []
    for doc in DOCS:
        title = doc.title.lower()
        body = doc.body.lower()
        tags = " ".join(doc.tags).lower()
        score = 0
        matched: list[str] = []
        for term, weight in terms:
            if term in title:
                score += weight * 2  # 标题命中权重翻倍
                matched.append(term)
            elif term in body or term in tags:
                score += weight
                matched.append(term)
        if score:
            snippet = doc.body[:_SNIPPET_CHARS] + ("…" if len(doc.body) > _SNIPPET_CHARS else "")
            hits.append(
                DocHit(
                    doc_id=doc.doc_id,
                    title=doc.title,
                    snippet=snippet,
                    tags=list(doc.tags),
                    score=score,
                    matched_terms=matched,
                )
            )
    # 分数相同按 doc_id 排序，保证同一查询的结果顺序稳定、可回归
    hits.sort(key=lambda hit: (-hit.score, hit.doc_id))
    return SearchDocsResult(query=args.query, hits=hits[: args.limit])


# ---------------------------------------------------------------- get_room


def _lookup_room(room_id: str) -> Room:
    room = ROOMS.get(room_id)
    if room is None:
        raise ToolError("room_not_found", f"会议室 {room_id} 不存在，可用编号：{', '.join(ROOMS)}")
    return room


def _get_room(args: GetRoomArgs, _ctx: ToolContext) -> GetRoomResult:
    room = _lookup_room(args.room_id)
    return GetRoomResult(
        room=RoomInfo(
            room_id=room.room_id,
            name=room.name,
            capacity=room.capacity,
            hourly_rate_yuan=room.hourly_rate_yuan,
            available=room.available,
            features=list(room.features),
        )
    )


# ---------------------------------------------------------------- estimate_budget


def _yuan(amount: Decimal, *, rounding: str = ROUND_HALF_UP) -> int:
    """Decimal → 整数元。金额全程用 Decimal(str(x)) 而不是 float，避免二进制小数误差。"""
    return int(amount.quantize(Decimal("1"), rounding=rounding))


def _estimate_budget(args: EstimateBudgetArgs, _ctx: ToolContext) -> EstimateBudgetResult:
    rate = ROOMS[args.room_id].hourly_rate_yuan if args.room_id else PRICING.default_hourly_rate
    venue_fee = _yuan(Decimal(rate) * Decimal(str(args.duration_hours)))
    tea_break = PRICING.tea_break_per_person * args.attendees
    materials = PRICING.materials_per_person * args.attendees
    subtotal = venue_fee + tea_break + materials
    # 应急预留向上取整：预留宁可多一元，不能少一元
    contingency = _yuan(
        Decimal(subtotal) * Decimal(str(PRICING.contingency_rate)), rounding=ROUND_CEILING
    )
    total = subtotal + contingency
    per_person = (total + args.attendees - 1) // args.attendees  # 向上取整的人均
    return EstimateBudgetResult(
        attendees=args.attendees,
        duration_hours=args.duration_hours,
        room_id=args.room_id,
        breakdown_yuan={
            "venue_fee": venue_fee,
            "tea_break": tea_break,
            "materials": materials,
            "contingency": contingency,
        },
        total_yuan=total,
        per_person_yuan=per_person,
    )


# ---------------------------------------------------------------- create_event_draft


def _describe_draft(args: BaseModel) -> str:
    draft = CreateEventDraftArgs.model_validate(args)
    return (
        f"创建草案《{draft.title}》{draft.start_at:%Y-%m-%d %H:%M} "
        f"{draft.room_id}，{draft.attendees} 人，{draft.duration_hours:g} 小时"
    )


def _create_draft(drafts: Store, ids: IdGenerator) -> Callable[[BaseModel, ToolContext], BaseModel]:
    def handler(args: BaseModel, ctx: ToolContext) -> CreateEventDraftResult:
        draft_args = CreateEventDraftArgs.model_validate(args)
        room = _lookup_room(draft_args.room_id)
        # 先检查全部业务规则，再写入：保证 ToolError 抛出时没有留下半成品
        if draft_args.start_at <= ctx.executed_at:
            # "不能是过去"依赖当前时间，schema 表达不了，只能在处理器里做服务端校验
            raise ToolError(
                "start_in_past",
                f"开始时间 {draft_args.start_at.isoformat()} 不晚于当前时间 {ctx.executed_at.isoformat()}",
            )
        if not room.available:
            raise ToolError("room_unavailable", f"{room.room_id} {room.name} 当前不可预订")
        if room.capacity < draft_args.attendees:
            raise ToolError(
                "capacity_exceeded",
                f"{room.room_id} 核定 {room.capacity} 人，无法容纳 {draft_args.attendees} 人",
            )
        estimate = _estimate_budget(
            EstimateBudgetArgs(
                attendees=draft_args.attendees,
                duration_hours=draft_args.duration_hours,
                room_id=draft_args.room_id,
            ),
            ctx,
        )
        within_budget = (
            None if draft_args.budget_cap_yuan is None
            else estimate.total_yuan <= draft_args.budget_cap_yuan
        )
        event_id = ids("evt")
        drafts.set(
            event_id,
            {
                **draft_args.model_dump(mode="json"),
                "event_id": event_id,
                "status": "draft",
                "estimated_total_yuan": estimate.total_yuan,
                "within_budget": within_budget,
                "created_at": ctx.executed_at.isoformat(),
            },
        )
        return CreateEventDraftResult(
            event_id=event_id,
            title=draft_args.title,
            room_id=draft_args.room_id,
            start_at=draft_args.start_at,
            duration_hours=draft_args.duration_hours,
            attendees=draft_args.attendees,
            estimated_total_yuan=estimate.total_yuan,
            budget_cap_yuan=draft_args.budget_cap_yuan,
            within_budget=within_budget,
            status="draft",
        )

    return handler


# ---------------------------------------------------------------- publish_event


def _describe_publish(drafts: Store) -> Callable[[BaseModel], str]:
    def summarize(args: BaseModel) -> str:
        event_id = PublishEventArgs.model_validate(args).event_id
        draft = drafts.get(event_id)
        if draft is None:
            return f"发布活动 {event_id}（草案不存在）"
        return (
            f"发布活动《{draft['title']}》（{event_id}，{str(draft['start_at'])[:16]}，"
            f"{draft['room_id']}，{draft['attendees']} 人，预计 {draft['estimated_total_yuan']} 元）"
        )

    return summarize


def _publish(drafts: Store) -> Callable[[BaseModel, ToolContext], BaseModel]:
    def handler(args: BaseModel, ctx: ToolContext) -> PublishEventResult:
        event_id = PublishEventArgs.model_validate(args).event_id
        if ctx.approval_id is None:
            # Toolkit 已保证需审批的工具不会无审批执行；这里防御性地守住不变量
            raise RuntimeError("publish_event 必须携带审批 ID 才能执行")
        draft = drafts.get(event_id)
        if draft is None:
            raise ToolError("event_not_found", f"活动 {event_id} 不存在")
        if draft["status"] == "published":
            raise ToolError(
                "already_published",
                f"活动已于 {draft['published_at']} 发布（审批 {draft['approval_id']}）",
            )
        published_at = ctx.executed_at
        draft |= {
            "status": "published",
            "published_at": published_at.isoformat(),
            "approval_id": ctx.approval_id,
        }
        drafts.set(event_id, draft)
        # 示例只更新本地状态；真实场景应在这里调用通知服务，并同样记录审计日志
        return PublishEventResult(
            event_id=event_id,
            title=draft["title"],
            status="published",
            published_at=published_at,
            approval_id=ctx.approval_id,
            channel="simulated",
        )

    return handler


# ---------------------------------------------------------------- 注册


def build_tools(*, drafts: Store, ids: IdGenerator = default_new_id) -> dict[str, Tool]:
    """构造五个工具。``drafts`` 存活动草案；``ids`` 生成 event_id，测试中可换成 CounterIds。

    description 既说明做什么，也划清不做什么：模型据此决定何时调用，也据此判断结果能否
    当作事实引用。
    """
    tools = (
        Tool(
            "search_docs",
            "按关键词搜索协会知识库，返回标题、摘要、标签和得分。只搜索本地样例文档，"
            "不访问互联网；没有命中时返回空列表而不是报错。",
            SearchDocsArgs,
            _search_docs,
        ),
        Tool(
            "get_room",
            "按编号查询会议室登记的容量、小时费率、档期标记和设备。不预订、不查询实时日程；"
            "编号不存在返回 room_not_found。",
            GetRoomArgs,
            _get_room,
        ),
        Tool(
            "estimate_budget",
            "按人数和时长估算活动预算：场地费、茶歇、物料和 10% 应急预留，金额为整数元。"
            "不含餐饮、讲师和交通；不创建任何记录。",
            EstimateBudgetArgs,
            _estimate_budget,
        ),
        Tool(
            "create_event_draft",
            "创建活动草案（不预订场地、不发布）。开始时间必须晚于当前时间，会议室须有档期"
            "且容量足够，否则拒绝；预算上限只做比较不拦截。",
            CreateEventDraftArgs,
            _create_draft(drafts, ids),
            mutating=True,
            summarizer=_describe_draft,
        ),
        Tool(
            "publish_event",
            "把已创建的活动草案标记为已发布并记录审批编号；示例不发送真实通知。"
            "必须经审批后执行；活动不存在或已发布时拒绝。",
            PublishEventArgs,
            _publish(drafts),
            mutating=True,
            requires_approval=True,
            summarizer=_describe_publish(drafts),
        ),
    )
    return {tool.name: tool for tool in tools}
