"""运行一次协会工具包演示。

前四个工具自动执行；publish_event 先进入待审批，批准后才发布；写操作全部带幂等键。
默认非交互：审批人固定返回 pending，演示随后调用 resolve_approval 批准，因此流程可重复。
加 --interactive 则在终端询问审批人；加 --fresh 清空 runs/ 下的状态和日志。

草案、幂等记录和 JSONL 日志写在 Lab 目录的 runs/ 下（已被 .gitignore 忽略）。再次运行
时，同一幂等键会直接命中上次结果，可以看到 replayed 与 already_published 两种分支。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from . import (
    Approver,
    ConsoleApprover,
    JsonFileStore,
    JsonLogger,
    StaticApprover,
    Toolkit,
    build_tools,
)

LAB_DIR = Path(__file__).resolve().parents[2]
RUNS_DIR = LAB_DIR / "runs"
STATE_FILES = ("drafts.json", "idempotency.json", "toolkit.jsonl")

DRAFT_ARGS: dict[str, Any] = {
    "title": "AI Agent 实战交流会",
    "room_id": "A201",
    "start_at": "2026-12-19T14:00:00+08:00",
    "duration_hours": 3,
    "attendees": 100,
    "budget_cap_yuan": 5000,
    "agenda": ["签到与开场", "案例分享", "分组讨论", "总结交流"],
    "notes": "演示数据",
}


def dump(value: Any) -> str:
    """统一用缩进 JSON 打印，便于和日志、评测报告对照。"""
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def step(title: str) -> None:
    print(f"\n=== {title} ===")


def build_demo_toolkit(interactive: bool, fresh: bool) -> tuple[Toolkit, JsonLogger]:
    """组装演示用 Toolkit。非交互时审批人固定返回 pending，由脚本稍后批准。"""
    if fresh:
        RUNS_DIR.mkdir(parents=True, exist_ok=True)
        for name in STATE_FILES:
            (RUNS_DIR / name).unlink(missing_ok=True)
    approver: Approver = ConsoleApprover() if interactive else StaticApprover("pending")
    logger = JsonLogger(RUNS_DIR / "toolkit.jsonl")
    toolkit = Toolkit(
        build_tools(drafts=JsonFileStore(RUNS_DIR / "drafts.json")),
        approver=approver,
        logger=logger,
        idempotency=JsonFileStore(RUNS_DIR / "idempotency.json"),
    )
    return toolkit, logger


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="协会工具包演示：自动执行、幂等与发布审批")
    parser.add_argument("--interactive", action="store_true", help="发布前在终端询问审批人")
    parser.add_argument("--fresh", action="store_true", help="清空 runs/ 下的草案、幂等记录和日志")
    options = parser.parse_args(argv)
    toolkit, logger = build_demo_toolkit(options.interactive, options.fresh)

    step("1. search_docs：查协会知识库（自动执行）")
    print(dump(toolkit.call("search_docs", {"query": "活动 审批 流程"}).model_dump(mode="json")))

    step("2. get_room：查会议室（自动执行；输入会先清洗成大写编号）")
    print(dump(toolkit.call("get_room", {"room_id": " a201 "}).model_dump(mode="json")))

    step("3. estimate_budget：估算预算（自动执行）")
    print(dump(toolkit.call(
        "estimate_budget", {"attendees": 100, "duration_hours": 3, "room_id": "A201"},
    ).model_dump(mode="json")))

    step("4. create_event_draft：创建草案（写操作，必须带幂等键）")
    draft = toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="demo-draft-001")
    print(dump(draft.model_dump(mode="json")))
    event_id = str(draft.result["event_id"])

    step("5. 同一幂等键再次调用：返回上次结果，不会重复创建")
    replay = toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="demo-draft-001")
    print(dump(replay.model_dump(mode="json")))

    step("6. publish_event：写操作 + 必须审批")
    publish = toolkit.call("publish_event", {"event_id": event_id}, idempotency_key="demo-publish-001")
    print(dump(publish.model_dump(mode="json")))

    step("7. 处理审批结果")
    if publish.status == "pending_approval":
        print("挂起的申请：", dump(toolkit.pending_approvals()))
        resolved = toolkit.resolve_approval(publish.approval_id, "approved", actor="秘书长（演示）")
        print("批准后执行：", dump(resolved.model_dump(mode="json")))
    elif publish.status == "rejected":
        print("审批被拒绝：草案仍是 draft，未发布。")
    elif publish.status == "replayed":
        print("命中上次运行的幂等记录：发布已完成，没有再次执行。")
    else:
        print("审批人已直接批准，发布完成。")

    step("8. 换新幂等键再次发布：即使批准，业务规则也会拒绝重复发布")
    again = toolkit.call("publish_event", {"event_id": event_id}, idempotency_key="demo-publish-002")
    if again.status == "pending_approval":
        print("新的申请进入待审批，批准后：")
        again = toolkit.resolve_approval(again.approval_id, "approved", actor="秘书长（演示）")
    print(dump(again.model_dump(mode="json")))

    step("JSON 日志（每次调用一条 tool.call，审批另有 approval.* 记录）")
    print(f"日志文件：{logger.path}")
    for line in logger.lines():
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
