"""Agent C：技术准备服务。

输入是一场比赛的信息，输出按周拆分的备赛计划。计划由确定性规则生成，便于测试复现；
真实系统中这一步通常由大模型完成，但对 Coordinator 来说没有区别——它只看到协议。

本服务用两个开关演示产物大小的两种结局：
- `verbosity`：模拟啰嗦的 Agent，让内联产物超过上限，任务以 ARTIFACT_TOO_LARGE 失败；
- `artifact_mode="reference"`：改为按引用交付，产物只含 URI，内容另行下载。
"""

from __future__ import annotations

import asyncio
from typing import Any

from .protocol import PREP_AUDIENCE, PREP_SCOPE, PREP_URL, AgentSkill, Artifact, Task, data_artifact
from .service import A2AService

PREP_SKILL = AgentSkill(
    id="build_prep_plan",
    name="备赛计划",
    description="根据比赛信息生成按周拆分的技术准备计划，含每周目标、主题、学时和里程碑",
    tags=("备赛", "计划"),
    examples=('{"contest": {"contest_id": "ct-1002", "name": "..."}, "weeks": 4}',),
)

# 不同主题对应的练习重点与学时。计划生成只依赖这些规则，不调用模型。
TRACKS: dict[str, tuple[tuple[str, int], ...]] = {
    "algorithm": (("复杂度分析与基础数据结构", 10), ("动态规划入门", 10), ("图算法", 8), ("模拟赛与复盘", 8)),
    "python": (("标准库与常用数据结构", 6), ("用 pytest 编写测试", 5), ("调用公开 API 并解析 JSON", 5), ("打包与发布一个小工具", 4)),
    "ai": (("问题定义与数据收集", 6), ("提示词设计与效果评估", 8), ("原型开发", 10), ("路演材料准备", 4)),
    "open-source": (("阅读贡献指南与代码规范", 4), ("搭建开发环境", 4), ("完成首个小修复", 8), ("提交与响应评审", 6)),
}
DEFAULT_TRACK: tuple[tuple[str, int], ...] = (("阅读赛题与规则", 4), ("基础练习", 10), ("模拟赛", 8), ("复盘与查漏", 4))
MAX_WEEKS = 12


def build_plan(contest: dict[str, Any], weeks: int) -> dict[str, Any]:
    """把比赛信息展开为 `weeks` 周的计划。主题按周轮换，最后一周固定为模拟与复盘。"""
    track = TRACKS.get(str(contest.get("topic")), DEFAULT_TRACK)
    plan_weeks = []
    for week in range(1, weeks + 1):
        topic, hours = track[(week - 1) % len(track)]
        plan_weeks.append(
            {
                "week": week,
                "goal": f"完成「{topic}」的练习",
                "topics": [{"name": topic, "hours": hours}],
                "milestone": "完成一次模拟并写复盘" if week == weeks else f"提交{topic}的练习记录",
            }
        )
    return {
        "contest_id": contest.get("contest_id"),
        "contest_name": contest.get("name"),
        "topic": contest.get("topic"),
        "weeks": plan_weeks,
        "total_hours": sum(item["topics"][0]["hours"] for item in plan_weeks),
        "risks": ["报名截止时间以主办方公告为准", "组队赛需要提前确定队友"],
    }


class TechnicalPrepService(A2AService):
    """技能 `build_prep_plan`：输入 {"contest": {...}, "weeks": N}，输出按周拆分的备赛计划。"""

    def __init__(
        self,
        *,
        secret: bytes,
        work_duration: float = 0.2,
        verbosity: int = 0,
        artifact_mode: str = "inline",
        **overrides: Any,
    ) -> None:
        super().__init__(
            name="technical-prep",
            description="协会比赛情报网络：生成技术准备计划",
            url=PREP_URL,
            audience=PREP_AUDIENCE,
            required_scopes={PREP_SCOPE},
            skills=(PREP_SKILL,),
            secret=secret,
            **overrides,
        )
        self.work_duration = work_duration
        self.verbosity = verbosity
        self.artifact_mode = artifact_mode

    async def run(self, task: Task, data: dict[str, Any]) -> list[Artifact]:
        contest = data.get("contest")
        if not isinstance(contest, dict) or not contest.get("contest_id"):
            raise ValueError("contest 必须是包含 contest_id 的对象")
        try:
            weeks = int(data.get("weeks", 4))
        except (TypeError, ValueError) as exc:
            raise ValueError("weeks 必须是整数") from exc
        if not 1 <= weeks <= MAX_WEEKS:
            raise ValueError(f"weeks 必须在 1 到 {MAX_WEEKS} 之间")

        await asyncio.sleep(self.work_duration)  # 模拟生成计划的耗时
        plan = build_plan(contest, weeks)
        if self.verbosity:
            # 每段约 4 KB 的参考摘录，用来把产物推过内联上限
            plan["reference_snippets"] = [
                f"参考摘录 {index}：" + "备赛资料摘录。" * 200 for index in range(self.verbosity)
            ]
        if self.artifact_mode == "reference":
            return [self.reference_artifact("prep-plan", plan)]
        return [data_artifact("prep-plan", plan)]
