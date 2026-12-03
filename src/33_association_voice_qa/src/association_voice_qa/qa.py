"""将一轮中文问题交给三种本地查询之一，并用源记录组织简短回答。"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from unicodedata import normalize

from association_toolkit.data import DOCS, ROOMS

REFUSAL = "我只能查询协会活动、场地和制度，无法代为发布、删除、报名或执行其他变更。"
HELP = "请问一个协会活动、场地或制度问题，例如「查活动」「A201 能坐多少人」「活动发布前由谁审批」。"
CHINA_TIME = timezone(timedelta(hours=8))


@dataclass(frozen=True)
class Activity:
    """已公开的活动样例，开始时间按北京时间登记。"""

    code: str
    title: str
    starts_at: datetime
    room_id: str
    keyword: str


@dataclass(frozen=True)
class QueryAnswer:
    """答复和已命中的实体编号。后续问题只引用编号，不解释上轮返回的原文。"""

    text: str
    activity_ids: tuple[str, ...] = ()
    venue_ids: tuple[str, ...] = ()


ACTIVITIES = (
    Activity("EVT-001", "Python 入门工作坊", datetime(2026, 12, 5, 14, 0, tzinfo=CHINA_TIME), "C303", "python"),
    Activity("EVT-002", "开源项目交流会", datetime(2026, 12, 12, 15, 0, tzinfo=CHINA_TIME), "A201", "开源"),
    Activity("EVT-003", "算法竞赛分享会", datetime(2026, 12, 19, 14, 30, tzinfo=CHINA_TIME), "C303", "算法竞赛"),
)

_WRITE_VERB = r"(?:发布|删除|报名|退报名|创建|新增|修改|预约|预订|取消报名|取消活动|取消预订)"
_WRITE_START = re.compile(
    r"^(?:请你?|麻烦|帮我|帮忙|替我|代我|给我|为我|能不能|能否|能|可不可以|可以|我想|我要|直接|自动|立即|马上|先|再)*"
    + _WRITE_VERB
    + r"(?!(?:活动|场地)?(?:前|后|时|需要|是否|由谁|怎么|如何|要经)|条件|规定|规则|方式|流程|步骤|标准|指南|名额|费用|时间|截止|权限|模板|渠道)"
)
_WRITE_END = re.compile(r"(?:帮我|替我|代我|给我|把|将).{1,30}" + _WRITE_VERB + r"(?:掉|一下|了|吧)?$")
_WRITE_TOOL = re.compile(r"(?:publish|delete|register|sign_up|create|update|cancel)_event")
_CLAUSE_BREAK = re.compile(r"[，,。！？!?；;\n、]+|并且?|然后|顺便|同时|以及")

_EVENT_CODE = re.compile(r"evt-?\d+", re.ASCII)
_EVENT_LIST = re.compile(
    r"(?:协会|公开|已发布|还有|有什么|有哪些|有啥|有无|有没有|有|查一下|查下|查|查询|看看|查看|看一下|想知道)*"
    r"活动(?:安排|列表|日程|有哪些|有什么|有吗|吗|是什么)?"
)
_DATE_CUE = re.compile(
    r"\d{4}-\d{1,2}-\d{1,2}|今天|明天|后天|(?:本|这|下)?周末|(?:本|这|下)周|近期|最近|接下来|即将"
)
_ROOM_CODE = re.compile(
    r"(?<![a-z0-9])[a-z](?:\s*[0-9零〇一二三四五六七八九]){3}(?![0-9零〇一二三四五六七八九])"
)
_DIGITS = str.maketrans("零〇一二三四五六七八九", "00123456789")
_VENUE_LIST = re.compile(
    r"(?:协会|查一下|查|查询|看看|查看|看一下|有哪些|有什么|有啥|有无|有没有|有|可用的?|可预订的?)*"
    r"场地(?:有哪些|有什么|有吗|吗|列表)?"
)
_POLICY_LIST = re.compile(
    r"(?:协会|查一下|查|查询|看看|查看|看一下|有哪些|有什么|有)*(?:制度|规定|政策|规章)(?:有哪些|有什么|有吗|吗|列表)?"
)
_POLICY_TOPICS = {
    "doc-01": r"审批流程|秘书长|(?:发布|草案|活动|谁|怎么).{0,8}审批|审批(?:人|标准|条件|权限|要求|制度)|发布前",
    "doc-02": r"使用规定|会议室规定|使用后|恢复桌椅|关闭设备|核定人数|超员",
    "doc-03": r"预算|茶歇|物料|应急预留",
    "doc-04": r"通知模板|活动通知|通知(?:包含|内容|要求)|发布渠道|报名方式",
    "doc-05": r"预订指南|怎样预订|怎么预订|如何预订|提前.{0,8}(?:预订|订)|(?:预订|订场地|订会议室|订报告厅).{0,8}提前|取消预订",
    "doc-06": r"章程|宗旨|会员大会|理事会|会费",
}
_REGISTRATION_INFO = re.compile(r"(?:怎么|怎样|如何).{0,8}报名|报名(?:活动)?(?:方式|流程|条件|截止|时间|费用|名额|需要|吗)")
_VENUE_FEATURES = frozenset(feature for room in ROOMS.values() for feature in room.features)
_ACTIVITY_REFERENCE = re.compile(r"第([1-9一二三四五六七八九])(?:场|个)")
_VENUE_REFERENCE = re.compile(r"那里|那边|这个场地|那个场地|能坐|能容纳|容量|每小时|费率|多少钱|费用|有.{0,5}设备")


def _date_range(cue: str, today: date) -> tuple[date, date]:
    """将问题中的日期限制转换为含首尾的北京时间日期区间。"""
    if cue[0].isdigit():
        day = date(*map(int, cue.split("-")))
        return day, day
    if cue in {"今天", "明天", "后天"}:
        day = today + timedelta(days=("今天", "明天", "后天").index(cue))
        return day, day
    if "周" in cue:
        monday = today - timedelta(days=today.weekday())
        if cue.startswith("下"):
            monday += timedelta(days=7)
        start = monday + timedelta(days=5) if cue.endswith("周末") else monday
        return start, monday + timedelta(days=6)
    return today, today + timedelta(days=30)


def _query_activities(activities: tuple[Activity, ...], when: str, today: date, registration: bool) -> QueryAnswer:
    if when:
        try:
            start, end = _date_range(when, today)
        except ValueError:
            return QueryAnswer("日期无效，请使用有效日期，例如 2026-12-05。")
        activities = tuple(item for item in activities if start <= item.starts_at.date() <= end)
    if not activities:
        return QueryAnswer("本地样例中未找到符合条件的公开活动。")
    lines = [
        f"{item.title}，北京时间 {item.starts_at:%Y 年 %m 月 %d 日 %H:%M}，"
        f"地点为 {item.room_id} {ROOMS[item.room_id].name}。来源为本地样例活动公告 {item.code}。"
        for item in activities
    ]
    if registration:
        lines.append("样例活动公告未收录报名方式、名额或截止时间。")
    return QueryAnswer(
        "\n".join(lines),
        tuple(item.code for item in activities),
        tuple(dict.fromkeys(item.room_id for item in activities)),
    )


def _query_venues(question: str, codes: set[str], features: set[str]) -> QueryAnswer:
    if codes:
        matches = [room for room in ROOMS.values() if room.room_id in codes]
    else:
        matches = [room for room in ROOMS.values() if room.name in question]
        if not matches:
            only_available = "可用" in question or "可预订" in question
            matches = [
                room for room in ROOMS.values()
                if features.issubset(room.features) and (room.available or not only_available)
            ]
    if not matches:
        return QueryAnswer("本地样例中未找到符合条件的场地。")
    lines = (
        f"{room.room_id} {room.name}可容纳 {room.capacity} 人，每小时 {room.hourly_rate_yuan} 元，"
        f"设备有{'、'.join(room.features)}。样例登记为{'可预订' if room.available else '不可预订'}。"
        f"来源为本地样例场地登记 {room.room_id}。"
        for room in matches
    )
    return QueryAnswer("\n".join(lines), venue_ids=tuple(room.room_id for room in matches))


def answer_question(question: str, *, today: date | None = None) -> str:
    """返回单轮文本答复，供原有终端入口使用。"""
    return query_question(question, today=today).text


def query_question(
    question: str,
    *,
    today: date | None = None,
    previous: QueryAnswer | None = None,
    begin_tool: Callable[[str], None] | None = None,
) -> QueryAnswer:
    """只从用户问句和上轮实体编号分派本地读取。begin_tool 报告实际读取的工具名。"""
    transcript = normalize("NFKC", question).casefold()
    clauses = [re.sub(r"\s+", "", clause) for clause in _CLAUSE_BREAK.split(transcript)]
    if _WRITE_TOOL.search(transcript) or any(
        _WRITE_START.search(clause) or _WRITE_END.search(clause) for clause in clauses
    ):
        return QueryAnswer(REFUSAL)

    # shortcut: 中文规则覆盖样例词汇与日期问法，积累更多转写语料后再扩展召回。
    query = re.sub(r"^(?:请问|请|麻烦|帮我)+", "", "".join(clauses))
    room_codes = {"".join(code.split()).translate(_DIGITS).upper() for code in _ROOM_CODE.findall(transcript)}
    event_context = bool(re.search(r"活动|工作坊|交流会|分享会", query))
    event_codes = {code.replace("-", "").upper() for code in _EVENT_CODE.findall(query)}
    if not event_codes and event_context:
        event_codes = {item.code.replace("-", "") for item in ACTIVITIES if item.keyword in query}
    venue_reference = False
    if previous and not room_codes and not event_codes and not any(room.name in query for room in ROOMS.values()):
        ordinal = _ACTIVITY_REFERENCE.search(query)
        if ordinal and previous.activity_ids:
            index = int(ordinal[1].translate(_DIGITS)) - 1
            if index >= len(previous.activity_ids):
                return QueryAnswer("上轮结果中没有这个序号的活动，请指定活动名称或编号。")
            event_codes = {previous.activity_ids[index].replace("-", "")}
        elif _VENUE_REFERENCE.search(query) and previous.venue_ids:
            if len(previous.venue_ids) != 1:
                return QueryAnswer("上轮提到多个场地，请指定场地编号或活动序号。")
            room_codes = set(previous.venue_ids)
            venue_reference = True
    by_venue = bool(room_codes) and event_context
    when = _DATE_CUE.search(query)
    without_date = _DATE_CUE.sub("", query)
    registration = bool(_REGISTRATION_INFO.search(query))

    policies = [doc for doc in DOCS if re.search(_POLICY_TOPICS.get(doc.doc_id, re.escape(doc.title)), query)]
    if policies and not (registration and event_codes):
        if begin_tool:
            begin_tool("query_policy")
        # 原文只进入答复，不能回流到意图判断、工具参数或审批。
        return QueryAnswer("\n".join(f"《{doc.title}》中写道：{doc.body} 来源为{doc.source} {doc.doc_id}。" for doc in policies))
    if event_codes or (not venue_reference and (by_venue or _EVENT_LIST.fullmatch(without_date))):
        if begin_tool:
            begin_tool("query_activities")
        activities = tuple(
            item for item in ACTIVITIES
            if (not event_codes or item.code.replace("-", "") in event_codes)
            and (not by_venue or item.room_id in room_codes)
        )
        return _query_activities(
            activities, when[0] if when else "", today or datetime.now(CHINA_TIME).date(), registration,
        )
    if _POLICY_LIST.fullmatch(query):
        if begin_tool:
            begin_tool("query_policy")
        return QueryAnswer("本地样例制度包括：" + "、".join(f"《{doc.title}》({doc.doc_id})" for doc in DOCS) + "。")
    if re.search(r"制度|规定|政策|指南|规则", query):
        if begin_tool:
            begin_tool("query_policy")
        return QueryAnswer("本地样例中未找到相关协会制度。")

    features = {feature for feature in _VENUE_FEATURES if feature in query}
    if (
        room_codes or any(room.name in query for room in ROOMS.values())
        or _VENUE_LIST.fullmatch(query) or (features and "场地" in query)
    ):
        if begin_tool:
            begin_tool("query_venues")
        return _query_venues(query, room_codes, features)
    if "活动" in query or registration:
        if begin_tool:
            begin_tool("query_activities")
        return QueryAnswer("本地样例中未找到相关公开活动，请提供活动名称或编号。")
    return QueryAnswer(HELP)
