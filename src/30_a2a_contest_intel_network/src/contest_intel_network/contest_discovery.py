"""Agent B：比赛发现服务。

数据来源、检索方式和运行框架都属于内部实现，Coordinator 看不到也不需要知道；对外只暴露
Agent Card 中的 `discover_contests` 技能。本例用一份虚构数据演示，运行时不访问网络。
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import Any

from .protocol import DISCOVERY_AUDIENCE, DISCOVERY_SCOPE, DISCOVERY_URL, AgentSkill, Artifact, Task, data_artifact
from .service import A2AService

DISCOVERY_SKILL = AgentSkill(
    id="discover_contests",
    name="比赛发现",
    description="按主题和时间窗口查找仍可报名的比赛，返回按报名截止日排序的清单",
    tags=("比赛", "发现"),
    examples=('{"topic": "python", "within_days": 90}',),
)

# 虚构的比赛清单。日期相对运行日计算，避免样例随时间推移失效。
CONTESTS: tuple[dict[str, Any], ...] = (
    {
        "contest_id": "ct-1001",
        "name": "天府算法马拉松",
        "topic": "algorithm",
        "format": "线上组队（3 人）",
        "difficulty": "中等",
        "organizer": "虚构：西南高校技术社团联合会",
        "registration_deadline_days": 21,
        "contest_days_from_now": 49,
        "tags": ["算法", "组队"],
    },
    {
        "contest_id": "ct-1002",
        "name": "高校 Python 应用挑战赛",
        "topic": "python",
        "format": "线上个人",
        "difficulty": "入门",
        "organizer": "虚构：青禾编程协会",
        "registration_deadline_days": 35,
        "contest_days_from_now": 70,
        "tags": ["Python", "应用开发"],
    },
    {
        "contest_id": "ct-1003",
        "name": "社团 AI 应用创新赛",
        "topic": "ai",
        "format": "线下路演",
        "difficulty": "进阶",
        "organizer": "虚构：江畔人工智能学会",
        "registration_deadline_days": 12,
        "contest_days_from_now": 95,
        "tags": ["AI", "路演"],
    },
    {
        "contest_id": "ct-1004",
        "name": "开源贡献 Sprint",
        "topic": "open-source",
        "format": "线上协作",
        "difficulty": "中等",
        "organizer": "虚构：校园开源社区",
        "registration_deadline_days": 60,
        "contest_days_from_now": 120,
        "tags": ["开源", "协作"],
    },
)


def find_contests(topic: str | None, within_days: int, today: date | None = None) -> list[dict[str, Any]]:
    """按主题和时间窗口筛选比赛，并补上具体日期。

    `within_days` 以比赛日为准：比赛日在窗口内的才返回。`topic` 为 None 时不过滤主题。
    """
    base = today or date.today()
    matches = []
    for contest in CONTESTS:
        if topic and contest["topic"] != topic:
            continue
        if contest["contest_days_from_now"] > within_days:
            continue
        matches.append(
            {
                **contest,
                "registration_deadline": (base + timedelta(days=contest["registration_deadline_days"])).isoformat(),
                "contest_date": (base + timedelta(days=contest["contest_days_from_now"])).isoformat(),
            }
        )
    return sorted(matches, key=lambda item: item["registration_deadline"])


class ContestDiscoveryService(A2AService):
    """技能 `discover_contests`：输入 {"topic": ..., "within_days": ...}，输出 {"contests": [...]}。"""

    def __init__(self, *, secret: bytes, work_duration: float = 0.3, **overrides: Any) -> None:
        super().__init__(
            name="contest-discovery",
            description="协会比赛情报网络：发现可报名的比赛",
            url=DISCOVERY_URL,
            audience=DISCOVERY_AUDIENCE,
            required_scopes={DISCOVERY_SCOPE},
            skills=(DISCOVERY_SKILL,),
            secret=secret,
            **overrides,
        )
        self.work_duration = work_duration
        self.run_count = 0  # 业务逻辑实际执行的次数，用于验证幂等命中时不会重复执行
        self.interrupted = 0  # 收到取消的次数，用于验证取消确实传到了业务代码

    async def run(self, task: Task, data: dict[str, Any]) -> list[Artifact]:
        topic = data.get("topic")
        if topic is not None and not isinstance(topic, str):
            raise ValueError("topic 必须是字符串")
        try:
            within_days = int(data.get("within_days", 90))
        except (TypeError, ValueError) as exc:
            raise ValueError("within_days 必须是整数") from exc
        if not 1 <= within_days <= 365:
            raise ValueError("within_days 必须在 1 到 365 之间")

        self.run_count += 1
        try:
            await asyncio.sleep(self.work_duration)  # 模拟检索耗时，给调用方留下观察 working 状态的时间
        except asyncio.CancelledError:
            self.interrupted += 1
            raise
        return [data_artifact("contests", {"contests": find_contests(topic, within_days)})]
