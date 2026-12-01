"""检查工作区的产物边界、写入失败和独立运行。"""

from dataclasses import asdict
from pathlib import Path

import pytest

from association_learning_assistant.workspace import State, Workspace


def test_state_and_workspace_are_separate(tmp_path):
    assert asdict(State()) == {
        "goal": "生成两周 Python 学习路线",
        "phase": "collecting_material",
        "days": 14,
    }
    a = Workspace(tmp_path / "A" / "workspace")
    b = Workspace(tmp_path / "B" / "workspace")
    assert a.write("evidence.md", "协会资料\n") == a.root / "evidence.md"
    assert a.read("evidence.md") == "协会资料\n"
    with pytest.raises(FileNotFoundError):
        b.read("evidence.md")


def test_workspace_rejects_unlisted_paths_and_links(tmp_path):
    outside = tmp_path / "private.md"
    outside.write_text("私有资料", encoding="utf-8")
    workspace = Workspace(tmp_path / "workspace")
    (workspace.root / "evidence.md").symlink_to(outside)

    for name in (str(outside), "../private.md", "memory.json", "evidence.md"):
        with pytest.raises(PermissionError):
            workspace.read(name)
        with pytest.raises(PermissionError):
            workspace.write(name, "禁止写入")
    assert outside.read_text(encoding="utf-8") == "私有资料"


def test_workspace_keeps_previous_artifact_when_replace_fails(tmp_path, monkeypatch):
    workspace = Workspace(tmp_path)
    workspace.write("draft.md", "旧草稿")
    workspace.write("draft.md", "当前草稿")

    def fail_replace(self, target):
        raise OSError("模拟替换失败")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="模拟替换失败"):
        workspace.write("draft.md", "新草稿")
    assert workspace.read("draft.md") == "当前草稿"
    assert {file.name for file in tmp_path.iterdir()} == {"draft.md"}
