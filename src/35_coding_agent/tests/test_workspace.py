"""验证路径边界、补丁语义，以及跳过缓存的快照与 diff。"""

import os

import pytest

from coding_agent.tools import ToolError, Tools
from coding_agent.workspace import Workspace, copy_tree, diff_snapshots, snapshot


def test_resolve_rejects_escape_through_parent_or_symlink(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("工作区外", encoding="utf-8")
    (root / "alias.txt").symlink_to(outside)
    workspace = Workspace(root)
    workspace.write_text("real.txt", "工作区内")

    assert workspace.read_text("real.txt") == "工作区内"
    assert workspace.files() == ["real.txt"]
    for path in ("../secret.txt", "alias.txt", str(outside)):
        with pytest.raises(PermissionError):
            workspace.resolve(path)
        with pytest.raises(PermissionError):
            workspace.read_text(path)
        with pytest.raises(PermissionError):
            workspace.write_text(path, "尝试修改")
    for path in ("", None, 3):
        with pytest.raises(ValueError):
            workspace.resolve(path)
    assert outside.read_text(encoding="utf-8") == "工作区外"
    assert not list(tmp_path.glob("*.tmp"))


def test_apply_patch_requires_unique_match_and_is_atomic(tmp_path):
    workspace = Workspace(tmp_path)
    workspace.write_text("calc.py", "def f(x):\n    return x * 2\n\n\ndef g(x):\n    return x * 2\n")
    tools = Tools(workspace)

    with pytest.raises(ToolError, match="出现 2 次"):
        tools.call("apply_patch", {"path": "calc.py", "patch": [{"old": "    return x * 2", "new": "    return x"}]})
    assert workspace.read_text("calc.py").count("return x * 2") == 2

    # 第一块应用后，剩下的 return x * 2 只有一处，第二块就能唯一匹配
    result = tools.call("apply_patch", {"path": "calc.py", "patch": [
        {"old": "def f(x):\n    return x * 2", "new": "def f(x):\n    return x * 3"},
        {"old": "    return x * 2", "new": "    return x ** 2"},
    ]})
    assert result == {"path": "calc.py", "applied": 2, "created": False, "lines": 6}
    assert workspace.read_text("calc.py") == "def f(x):\n    return x * 3\n\n\ndef g(x):\n    return x ** 2\n"

    # 第二块不匹配时整体放弃，第一块也不生效
    with pytest.raises(ToolError, match="第 2 个块"):
        tools.call("apply_patch", {"path": "calc.py", "patch": [
            {"old": "def f(x):", "new": "def h(x):"}, {"old": "不存在的内容", "new": ""},
        ]})
    assert workspace.read_text("calc.py").startswith("def f(x):")
    assert not list(tmp_path.glob(".*.tmp"))


def test_apply_patch_creates_new_file_only_with_single_empty_old(tmp_path):
    workspace = Workspace(tmp_path)
    (tmp_path / "pkg").mkdir()
    tools = Tools(workspace)

    result = tools.call("apply_patch", {"path": "pkg/new.py", "patch": [{"old": "", "new": "VALUE = 1\n"}]})
    assert result["created"] is True and result["lines"] == 1
    assert workspace.read_text("pkg/new.py") == "VALUE = 1\n"
    with pytest.raises(ToolError, match="只能有一个 old 为空串"):
        tools.call("apply_patch", {"path": "other.py", "patch": [{"old": "x", "new": "y"}]})
    with pytest.raises(ToolError, match="父目录不存在"):
        tools.call("apply_patch", {"path": "missing/dir.py", "patch": [{"old": "", "new": "x"}]})
    with pytest.raises(ToolError, match="不能用空的 old"):
        tools.call("apply_patch", {"path": "pkg/new.py", "patch": [{"old": "", "new": "x"}]})
    assert not (tmp_path / "other.py").exists() and not (tmp_path / "missing").exists()


def test_snapshot_and_diff_skip_caches_and_count_lines(tmp_path):
    before_dir, after_dir = tmp_path / "before", tmp_path / "after"
    for directory in (before_dir, after_dir):
        (directory / "app").mkdir(parents=True)
    (before_dir / "app" / "a.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    (after_dir / "app" / "a.py").write_text("one\nTWO\nthree\n", encoding="utf-8")
    (after_dir / "app" / "new.py").write_text("n", encoding="utf-8")
    (after_dir / "app" / "__pycache__").mkdir()
    (after_dir / "app" / "__pycache__" / "a.pyc").write_bytes(b"x")
    (after_dir / ".pytest_cache").mkdir()
    (after_dir / ".pytest_cache" / "nodeids").write_text("", encoding="utf-8")

    before = snapshot(before_dir)
    diff = diff_snapshots(before, snapshot(after_dir))

    assert list(before) == ["app/a.py"]
    assert [(c.path, c.status, c.added, c.removed) for c in diff.changes] == [
        ("app/a.py", "modified", 1, 1), ("app/new.py", "added", 1, 0),
    ]
    assert "-two\n+TWO\n" in diff.patch and "+++ b/app/new.py\n@@ -0,0 +1 @@\n+n\n" in diff.patch
    assert diff.changes_with("added")[0].path == "app/new.py"

    (after_dir / "app" / "a.py").unlink()
    removed = diff_snapshots(before, snapshot(after_dir)).changes_with("removed")
    assert [(c.path, c.added, c.removed) for c in removed] == [("app/a.py", 0, 3)]


def test_copy_and_workspace_exclude_links_special_files_and_metadata(tmp_path):
    source, copy = tmp_path / "source", tmp_path / "copy"
    source.mkdir()
    outside = tmp_path / "outside"
    outside.write_text("工作区外", encoding="utf-8")
    (source / "outer_link").symlink_to(outside)
    (source / ".git").mkdir()
    (source / ".git" / "config").write_text("元数据", encoding="utf-8")
    os.mkfifo(source / "pipe")
    workspace = Workspace(source)
    workspace.write_text("data.txt", "测试内容")
    (source / "inner_link").symlink_to("data.txt")
    with pytest.raises(PermissionError):
        workspace.read_text("inner_link")
    with pytest.raises(PermissionError):
        workspace.read_text(".git/config")
    with pytest.raises(ValueError):
        workspace.read_text("pipe")

    copy_tree(source, copy)

    assert list(copy.iterdir()) == [copy / "data.txt"]
    assert snapshot(source) == snapshot(copy) == {"data.txt": "测试内容".encode()}
