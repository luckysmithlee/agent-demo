"""路由用户目标，运行两套框架并用 Skill 模板显示策划方案。"""

import argparse
import asyncio
import json
import sys
from datetime import datetime, timedelta
from string import Template
from uuid import uuid4
from zoneinfo import ZoneInfo

from association_toolkit.schemas import EstimateBudgetResult, GetRoomResult, SearchDocsResult
from pydantic import ValidationError
from skill_loader import Skill

from . import agents_version, graph_version
from .client import connect_tools
from .skill import load_event_skill
from .workflow import Confirm, EventRequest, Trace, read_result

DEMO_GOAL = "帮我策划一次 100 人分享会"


def render_plan(template: Template, report: dict) -> str:
    """展示证据、草案回执及下一步需要负责人确认的事项。"""
    request, evidence = report["request"], report["evidence"]
    room = read_result(evidence.get("get_room_status", {}), GetRoomResult)
    budget = read_result(evidence.get("estimate_budget", {}), EstimateBudgetResult)
    rules = read_result(evidence.get("search_rules", {}), SearchDocsResult)
    result = (report["draft"] or {}).get("result") or {}
    pending = report["problems"] + ["向负责人确认实际档期、设备需求、议程和报名安排。"]
    venue_text = "场地信息待确认。"
    if room:
        info = room.room
        available = "可用" if info.available else "不可用"
        devices = "、".join(info.features) or "暂无登记"
        venue_text = f"{info.room_id} {info.name}，容纳 {info.capacity} 人，登记状态{available}，设备{devices}。"
    budget_text = "金额待确认。"
    if budget:
        fee_labels = {"venue_fee": "场地", "tea_break": "茶歇", "materials": "物料", "contingency": "应急预留"}
        fees = "、".join(f"{fee_labels.get(key, key)} {amount} 元" for key, amount in budget.breakdown_yuan.items())
        budget_text = f"按候选场地费率估算，共 {budget.total_yuan} 元。{fees}"
    draft_text = {
        "preview": "预览，草案尚未保存。",
        "blocked": "证据或输入待核对，草案尚未保存。",
        "rejected": "本次审批未通过，未调用草案保存工具。",
        "error": "未取得可验证的草案保存回执。",
    }.get(report["status"])
    if report["status"] == "saved":
        draft_text = f'已核对内部草案 `{result["event_id"]}`，MCP 状态 `{report["draft"]["status"]}`。'
    return template.substitute(
        title=request["title"], attendees=request["attendees"],
        schedule=f'{request["start_at"]} 开始，预计 {request["hours"]:g} 小时（拟定）。',
        venue=venue_text, budget=budget_text,
        rules="\n".join(f"- [{hit.doc_id}] {hit.title} · {hit.snippet}" for hit in (rules.hits if rules else []))
        or "规则证据待确认。",
        draft=draft_text, pending="\n".join(f"- {item}" for item in pending),
    )


async def run_lesson(mode: str, request: EventRequest, skill: Skill, *, confirm: Confirm, trace: Trace) -> dict[str, dict]:
    """让两版共用一条 MCP 连接，以便观察同键写入的幂等重放。"""
    reports = {}
    async with connect_tools(save_draft=request.save_draft) as tools:
        if mode in {"agents", "both"}:
            refs = [
                (skill.root / "references" / path).read_text(encoding="utf-8") for path in ("venue.md", "budget.md")
            ]
            reports["agents"] = await agents_version.run(
                request, tools, instructions="\n\n".join([skill.instructions, *refs]), confirm=confirm, trace=trace,
            )
        if mode in {"langgraph", "both"}:
            reports["langgraph"] = await graph_version.run(request, tools, confirm=confirm, trace=trace)
    return reports


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("framework", choices=("agents", "langgraph", "both"))
    parser.add_argument("goal", nargs="?", default=DEMO_GOAL, help="仅用于 Skill 路由，活动字段由宿主提供。")
    parser.add_argument("--title")
    parser.add_argument("--attendees", type=int)
    parser.add_argument("--hours", type=float)
    parser.add_argument("--room", dest="room_id")
    parser.add_argument("--start-at", help="带时区的 ISO 8601 开始时间。")
    parser.add_argument("--save-draft", action="store_true", help="发起人工审批。")
    parser.add_argument("--trace", action="store_true", help="把框架的本地追踪写到标准错误。")
    parser.add_argument("--json", action="store_true", help="输出包括 MCP 证据的 JSON 报告。")
    args = parser.parse_args()
    skill = load_event_skill(args.goal)
    if skill is None:
        if args.json:
            print(json.dumps({"status": "not_triggered", "goal": args.goal}, ensure_ascii=False))
        else:
            print("未触发活动策划 Skill，请将该请求交给上层处理。")
        return 0

    fields = {key: getattr(args, key) for key in ("title", "attendees", "hours", "room_id", "start_at")}
    if args.goal == DEMO_GOAL:
        # 样例日期随运行日更新，草案审批会再次展示具体时间。
        start = (datetime.now(ZoneInfo("Asia/Shanghai")) + timedelta(days=14)).replace(
            hour=14, minute=0, second=0, microsecond=0,
        )
        defaults = {"title": "协会技术分享会", "attendees": 100, "hours": 2, "room_id": "A201", "start_at": start}
        fields = {key: defaults[key] if value is None else value for key, value in fields.items()}
    elif any(value is None for value in fields.values()):
        parser.error("自定义活动请提供 --title、--attendees、--hours、--room 和 --start-at。")
    try:
        request = EventRequest(**fields, idempotency_key=uuid4().hex, save_draft=args.save_draft)
    except ValidationError as exc:
        parser.error(str(exc))
    template = Template((skill.root / "templates" / "plan.md").read_text(encoding="utf-8"))

    def confirm(preview: dict) -> bool:
        print(render_plan(template, preview), file=sys.stderr)
        print(json.dumps(preview["draft_args"], ensure_ascii=False, indent=2), file=sys.stderr)
        print("输入 yes 保存这份内部草案，其他输入视为拒绝。", file=sys.stderr, flush=True)
        return sys.stdin.readline().strip().casefold() == "yes"

    def trace(event: str, data: dict) -> None:
        if args.trace:
            print(json.dumps({"event": event, **data}, ensure_ascii=False), file=sys.stderr)

    reports = asyncio.run(run_lesson(args.framework, request, skill, confirm=confirm, trace=trace))
    if args.json:
        print(json.dumps(reports, ensure_ascii=False, indent=2))
    else:
        for framework, report in reports.items():
            print(f"## {framework}\n\n{render_plan(template, report)}")
    return int(any(report["status"] in {"error", "blocked"} for report in reports.values()))


if __name__ == "__main__":
    raise SystemExit(main())
