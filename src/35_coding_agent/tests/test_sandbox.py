"""验证被编辑的 Python 测试也无法越过进程权限。"""

import sys

import pytest

from coding_agent import commands
from coding_agent.commands import run_child


def test_unavailable_sandbox_does_not_run_pytest(tmp_path, monkeypatch):
    def unavailable(*_args):
        raise OSError("沙箱不可用")

    def unexpected_run(*_args, **_kwargs):
        pytest.fail("沙箱初始化失败时不能直接运行 pytest")

    monkeypatch.setattr(commands, "sandbox_command", unavailable)
    monkeypatch.setattr(commands.subprocess, "run", unexpected_run)

    result = run_child([sys.executable, "-m", "pytest"], tmp_path, timeout=10)

    assert result["status"] == "error" and "沙箱不可用" in result["output"]


@pytest.mark.skipif(sys.platform != "darwin", reason="需要 macOS sandbox-exec")
def test_pytest_cannot_read_or_write_outside_use_network_or_run_git(tmp_path):
    root = tmp_path.resolve()
    outside = root / "outside.txt"
    outside.write_text("原始内容", encoding="utf-8")
    workspace = root / "workspace"
    workspace.mkdir()
    (workspace / "README.md").write_text("项目数据", encoding="utf-8")
    (workspace / "pytest.py").write_text("raise RuntimeError('本地模块不应接管启动')\n", encoding="utf-8")
    (workspace / "test_permissions.py").write_text(
        f"""import socket
import subprocess
import tempfile
from pathlib import Path

import pytest


def test_permissions():
    outside = Path({str(outside)!r})
    assert Path("README.md").read_text() == "项目数据"
    with tempfile.TemporaryFile() as scratch:
        scratch.write(b"ok")
    with pytest.raises(PermissionError):
        outside.read_text()
    with pytest.raises(PermissionError):
        outside.write_text("changed")
    with pytest.raises(PermissionError):
        Path("README.md").unlink()
    with pytest.raises(PermissionError):
        with socket.socket() as endpoint:
            endpoint.connect(("127.0.0.1", 9))
    with pytest.raises(PermissionError):
        subprocess.run(["/usr/bin/git", "--version"], check=True)
""",
        encoding="utf-8",
    )
    report = workspace / ".junit.xml"

    result = run_child(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "--junitxml", str(report)],
        workspace, timeout=10, report=report,
    )

    assert result["status"] == "ok" and result["exit_code"] == 0, result
    assert "1 passed" in result["output"]
    assert report.is_file()
    assert outside.read_text(encoding="utf-8") == "原始内容"
    assert not list(workspace.glob(".coding-agent-pytest-*"))
