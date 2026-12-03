"""用真实 stdio 服务验证两套框架的证据、审批和回执。"""

import asyncio
from datetime import datetime, timedelta, timezone
from string import Template

import pytest

from event_practice.__main__ import DEMO_GOAL, render_plan, run_lesson
from event_practice.skill import load_event_skill
from event_practice.workflow import EventRequest, draft_args, make_report


@pytest.mark.parametrize(
    ("save_draft", "approve", "room", "hours", "status", "graph_nodes"),
    [
        (False, True, "A201", 2, "preview", ["observe", "verify"]),
        (True, False, "A201", 2, "rejected", ["observe", "approval", "verify"]),
        (True, True, "A201", 2, "saved", ["observe", "approval", "save", "verify"]),
        (True, True, "B105", 2, "blocked", ["observe", "verify"]),
        (True, True, "A201", 12, "blocked", ["observe", "verify"]),
    ],
)
def test_frameworks_use_same_evidence_and_only_write_after_approval(save_draft, approve, room, hours, status, graph_nodes):
    request = EventRequest(
        title="协会技术分享会", attendees=100, hours=hours, room_id=room,
        start_at=datetime.now(timezone.utc) + timedelta(days=14),
        idempotency_key="compare-on-one-server", save_draft=save_draft,
    )
    skill = load_event_skill(DEMO_GOAL)
    assert skill is not None
    events, prompts = [], []

    def confirm(preview):
        prompts.append(preview["draft_args"].copy())
        assert all(tool["status"] == "ok" for tool in preview["evidence"].values())
        preview["draft_args"]["title"] = "批准界面不能修改草案参数"
        return approve

    reports = asyncio.run(run_lesson(
        "both", request, skill, confirm=confirm, trace=lambda event, data: events.append((event, data)),
    ))
    agents, graph = reports["agents"], reports["langgraph"]
    assert agents["status"] == graph["status"] == status
    assert {key: value["result"] for key, value in agents["evidence"].items()} == {
        key: value["result"] for key, value in graph["evidence"].items()
    }
    assert [data["node"] for event, data in events if event == "graph_update"] == graph_nodes
    calls = ["search_rules", "get_room_status", "estimate_budget"]
    if status == "saved":
        calls.append("create_event_draft")
    assert [data["tool"] for event, data in events if event == "sdk_tool_start"] == calls
    assert prompts == [draft_args(request)] * (2 if status in {"saved", "rejected"} else 0)

    if status == "saved":
        assert (agents["draft"]["status"], graph["draft"]["status"]) == ("ok", "replayed")
        assert agents["draft"]["result"] == graph["draft"]["result"]
        assert graph["draft"]["result"]["title"] == request.title
        assert graph["draft"]["result"]["estimated_total_yuan"] == 3190
        bad_draft = {**graph["draft"], "result": {**graph["draft"]["result"], "event_id": "invalid"}}
        assert make_report(request, graph["evidence"], draft=bad_draft)["status"] == "error"
    else:
        assert agents["draft"] is None and graph["draft"] is None

    if hours == 12:
        assert any("5000 元上限" in problem for problem in graph["problems"])
    template = Template((skill.root / "templates" / "plan.md").read_text(encoding="utf-8"))
    assert "协会技术分享会策划方案" in render_plan(template, graph)
