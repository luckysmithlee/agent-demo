"""覆盖跨进程审批恢复，以及审批和权限拒绝的终止路径。"""

import json
import subprocess
import sys
from pathlib import Path

import pytest


def run_workflow(db: Path, *args: str) -> dict:
    """每次新开进程，只通过指定的 SQLite 文件传递工作流状态。"""
    process = subprocess.run(
        [sys.executable, "-m", "langgraph_practice", "--db", str(db), *args],
        cwd=Path(__file__).resolve().parents[1] / "src",
        check=True,
        capture_output=True,
        encoding="utf-8",
    )
    return json.loads(process.stdout)


@pytest.mark.parametrize(("decision", "approved"), [("approve", True), ("reject", False)])
def test_resume_approval_in_new_process(tmp_path, decision, approved):
    db = tmp_path / "checkpoints.sqlite"
    pending = run_workflow(db, "start", "demo", "--role", "organizer", "--title", "Python 入门分享")
    draft = "活动公告｜Python 入门分享"
    assert pending["interrupts"][0]["draft"] == draft
    assert "approved" not in pending["state"]
    assert "published_title" not in pending["state"]

    result = run_workflow(db, "resume", "demo", decision)
    assert "interrupts" not in result
    state = result["state"]
    assert state["approved"] is approved
    if approved:
        assert state["published_title"] == draft
        assert state["verified"] is True
    else:
        assert "published_title" not in state
        assert "verified" not in state


def test_member_stops_before_approval(tmp_path):
    result = run_workflow(
        tmp_path / "checkpoints.sqlite", "start", "demo", "--role", "member", "--title", "Python 入门分享"
    )
    assert result == {"state": {"title": "Python 入门分享", "role": "member", "allowed": False}}
