"""虚构的协会资料：知识库文档、会议室和价目。

所有名称、容量、价格都是本地样例，不代表真实场地或实时档期；示例不会预订会议室，
也不会向任何人发送通知。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Doc:
    """知识库中的一篇文档。body 用于正文匹配，source 说明证据来源。"""

    doc_id: str
    title: str
    tags: tuple[str, ...]
    body: str
    source: str


@dataclass(frozen=True)
class Room:
    """会议室登记信息。available=False 表示当前不可预订（如维护中）。"""

    room_id: str
    name: str
    capacity: int
    hourly_rate_yuan: int
    available: bool
    features: tuple[str, ...]


@dataclass(frozen=True)
class Pricing:
    """预算标准：人均茶歇与物料、应急预留比例、未指定会议室时的标准小时费率。"""

    tea_break_per_person: int
    materials_per_person: int
    contingency_rate: float
    default_hourly_rate: int


LOCAL_SAMPLE = "本地样例：协会知识库"

DOCS: tuple[Doc, ...] = (
    Doc(
        "doc-01",
        "协会活动审批流程",
        ("审批", "流程"),
        "协会活动发布前需经秘书长审批。流程：提交活动草案（含场地、时间、预算）→ 审批人核对"
        "预算标准 → 批准后由运营发布通知。预算超过上限或场地容量不足的草案会被退回。",
        LOCAL_SAMPLE,
    ),
    Doc(
        "doc-02",
        "会议室使用规定",
        ("会议室", "场地"),
        "会议室按小时计费，协会会员享受价目表价格。使用后需恢复桌椅并关闭设备。超过核定"
        "人数的活动不得在会议室举办，应改用报告厅。",
        LOCAL_SAMPLE,
    ),
    Doc(
        "doc-03",
        "活动预算标准",
        ("预算", "茶歇", "物料"),
        "活动预算由场地费、茶歇、物料和应急预留组成。茶歇按 15 元/人，物料按 8 元/人，"
        "应急预留为前三项合计的 10%。单场活动预算上限默认 5000 元，超出需单独审批。",
        LOCAL_SAMPLE,
    ),
    Doc(
        "doc-04",
        "活动通知模板",
        ("通知", "模板"),
        "通知需包含主题、时间、地点、议程、报名方式和联系人。发布渠道为协会公众号与会员群；"
        "对外发布前须经审批。",
        LOCAL_SAMPLE,
    ),
    Doc(
        "doc-05",
        "场地预订指南",
        ("场地", "预订"),
        "预订场地需提供活动人数、时长和设备需求。报告厅需提前 7 天预订，会议室提前 3 天。"
        "预订确认后如需取消，应提前 48 小时通知。",
        LOCAL_SAMPLE,
    ),
    Doc(
        "doc-06",
        "协会章程（节选）",
        ("章程",),
        "协会宗旨是促进技术交流。会员大会每年召开一次，理事会每季度召开一次。活动经费"
        "来自会费与赞助，使用须符合预算标准。",
        LOCAL_SAMPLE,
    ),
)

ROOMS: dict[str, Room] = {
    room.room_id: room
    for room in (
        Room("A201", "报告厅", capacity=120, hourly_rate_yuan=300, available=True,
             features=("投影", "音响", "麦克风")),
        Room("B105", "会议室", capacity=60, hourly_rate_yuan=150, available=False,
             features=("电视屏幕", "白板")),
        Room("C303", "讨论室", capacity=30, hourly_rate_yuan=80, available=True,
             features=("白板",)),
    )
}

PRICING = Pricing(
    tea_break_per_person=15,
    materials_per_person=8,
    contingency_rate=0.10,
    default_hourly_rate=200,
)
