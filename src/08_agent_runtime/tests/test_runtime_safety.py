"""覆盖工具目录边界和超时后的副作用。"""

import os
import time

import pytest

from agent_runtime import NoteTools, run_agent


def test_note_tools_reject_traversal_symlinks_and_directory_replacement(tmp_path):
    notes, workspace, outside = (tmp_path / name for name in ("notes", "workspace", "outside"))
    for path in (notes, workspace, outside):
        path.mkdir()
    (outside / "secret.md").write_text("secret")
    (notes / "link.md").symlink_to(outside / "secret.md")
    (workspace / "link.md").symlink_to(outside / "secret.md")
    tools = NoteTools(notes, workspace)
    with pytest.raises(ValueError):
        tools.read_note("../outside/secret.md")
    with pytest.raises(OSError):
        tools.read_note("link.md")
    with pytest.raises(ValueError):
        tools.save_report("../outside/escape", "x")
    with pytest.raises(FileExistsError):
        tools.save_report("link", "x")
    workspace.rename(tmp_path / "old-workspace")
    workspace.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError):
        tools.save_report("escape", "x")
    assert (outside / "secret.md").read_text() == "secret"
    assert not (outside / "escape.md").exists()


def test_timeout_stops_delayed_write(tmp_path):
    class SlowTools:
        def save_report(self, title, content):
            time.sleep(0.2)
            (tmp_path / "late.md").write_text(content)
            return "late.md"

    actions = iter([
        {"kind": "tool", "tool_call": {"name": "save_report", "arguments": {"title": "late", "content": "x"}}},
        {"kind": "final", "final_answer": "保存完成"},
    ])
    result = run_agent("保存", lambda _: next(actions), SlowTools(), tool_timeout=0.03)
    time.sleep(0.3)
    assert result.status == "tool_error"
    assert "未确认完成" in result.answer
    assert not (tmp_path / "late.md").exists()


def test_large_call_cannot_write_before_context_check(tmp_path):
    class Tools:
        def save_report(self, title, content):
            (tmp_path / "written.md").write_text(content)

    action = {"kind": "tool", "tool_call": {"name": "save_report", "arguments": {"title": "x", "content": "x" * 30000}}}
    result = run_agent("保存", lambda _: action, Tools())
    assert result.status == "context_limit"
    assert result.tool_calls == 0
    assert not (tmp_path / "written.md").exists()
