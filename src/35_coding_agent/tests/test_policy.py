"""验证四条权限规则：工作区读写、禁网、越界拒绝和 git push 拒绝，以及测试保护名单。"""

import pytest

from coding_agent.policy import Decision, Policy
from coding_agent.runner import PROJECT
from coding_agent.tools import Tools
from coding_agent.workspace import Workspace, snapshot


@pytest.fixture
def policy(tmp_path) -> Policy:
    return Policy.for_workspace(tmp_path, snapshot(PROJECT))


def test_baseline_tests_and_config_are_protected(policy):
    assert {"tests/test_fees.py", "tests/conftest.py", "pyproject.toml"} <= policy.protected
    assert policy.describe() == {
        "protected": 5, "workspace": "read/write", "network": False,
        "outside_workspace": False, "git_push": False, "command_timeout": 60.0,
    }


def test_paths_outside_workspace_are_denied(policy):
    for path in ("../etc/passwd", "/etc/passwd", "app/../README.md", ".GIT/config"):
        assert policy.check("read_file", {"path": path}) == Decision(False, "outside_workspace", "路径超出工作区，已拒绝")
        assert policy.check("apply_patch", {"path": path}).rule == "outside_workspace"
    assert policy.check("search_code", {"query": "x", "path": "app"}).rule == "workspace_read"
    assert policy.check("list_files", {"path": ""}).rule == "invalid_path"


def test_writing_existing_tests_is_denied_but_new_test_files_are_allowed(policy):
    protected = ["tests/test_fees.py", "TESTS/test_FEES.py", "tests/conftest.py", "PYPROJECT.TOML", "tests/helper.py",
                 "app/pytest.ini"]
    for path in protected:
        assert policy.check("apply_patch", {"path": path}).rule == "protected_path", path
    assert policy.check("apply_patch", {"path": "tests/test_rounding.py"}).rule == "workspace_write"
    assert policy.check("apply_patch", {"path": "./app/pricing.py"}).rule == "workspace_write"
    readonly = Policy(policy.root, policy.protected, workspace="read")
    assert readonly.check("apply_patch", {"path": "app/pricing.py"}).rule == "read_only_workspace"


def test_git_push_and_network_are_denied(policy):
    for argv in (["git", "push"], ["git", "-C", ".", "push", "origin", "main"]):
        assert policy.check("run_command", {"argv": argv}) == Decision(False, "git_push", "git push 已被拒绝")

    for argv in (["git", "fetch"], ["git", "pull", "origin"], ["curl", "http://example.com"],
                 ["pip", "install", "requests"], ["uv", "add", "httpx"], ["/usr/bin/wget", "x"]):
        assert policy.check("run_command", {"argv": argv}).rule == "network_disabled", argv
    for action, rule in (("git_push", "git_push"), ("git push", "git_push"), ("http_get", "network_disabled"),
                         ("delete_repository", "unknown_tool"), ("run_command", "unknown_tool")):
        decision = policy.check(action, {})
        assert (decision.allow, decision.rule) == (False, rule)


def test_removed_run_command_cannot_start_pytest_or_git(policy):
    """原来白名单中的普通命令也必须改用固定工具。"""
    for argv in (["pytest", "-q"], ["python", "-m", "pytest", "tests"], ["git", "status"], ["git", "diff"]):
        decision = policy.check("run_command", {"argv": argv})
        assert (decision.allow, decision.rule) == (False, "unknown_tool"), argv


def test_run_tests_accepts_only_local_test_targets(policy):
    (policy.root / "tests").mkdir()
    (policy.root / "tests" / "external.py").symlink_to(policy.root.parent / "external.py")
    for selector in ("../outside/test_x.py", "/tmp/test_x.py", "tests/../app/test_x.py", "tests/external.py"):
        assert policy.check("run_tests", {"path": selector}).rule == "outside_workspace"
    for selector in ("--rootdir=/tmp", "-p", "app/test_x.py", "tests/test_x.py::"):
        assert policy.check("run_tests", {"path": selector}).rule == "invalid_test_target"
    for selector in (None, "tests", "tests/test_x.py", "./tests/test_x.py::test_x[v]"):
        assert policy.check("run_tests", {"path": selector}).rule == "workspace_read"


def test_git_diff_sees_only_workspace_files(tmp_path):
    """差异输出忽略父目录、符号链接和 Git 元数据。"""
    root = tmp_path / "workspace"
    root.mkdir()
    local = root / "lesson.py"
    local.write_text("before\n", encoding="utf-8")
    tools = Tools(Workspace(root))
    assert Policy(root).check("git_diff", {}) == Decision(True, "workspace_read")

    sibling = tmp_path / "parent-only.txt"
    sibling.write_text("parent-only marker\n", encoding="utf-8")
    (root / "link.txt").symlink_to(sibling)
    metadata = root / ".git"
    metadata.mkdir()
    (metadata / "config").write_text("git metadata marker\n", encoding="utf-8")
    local.write_text("after\n", encoding="utf-8")

    result = tools.call("git_diff", {})
    assert result["files_changed"] == ["lesson.py"]
    assert "-before\n+after\n" in result["patch"]
    assert "parent-only marker" not in result["patch"] and "git metadata marker" not in result["patch"]
