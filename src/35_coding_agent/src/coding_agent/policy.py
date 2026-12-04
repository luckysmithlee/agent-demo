"""在调用工具前判定权限，并保护已有测试和配置。"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Literal
from unicodedata import normalize

from .workspace import is_test_file, resolve_path, resolve_test_target

# 收集测试、配置运行环境的入口，任何目录下都不允许新增或修改。
PROTECTED_NAMES = frozenset({
    "pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini", "conftest.py",
    "sitecustomize.py", "usercustomize.py",
})
PROTECTED_TOP_LEVEL = PROTECTED_NAMES | {"setup.py", "requirements.txt", "requirements-dev.txt"}
TEST_DIRECTORY = "tests/"
NETWORK_ACTIONS = frozenset({"curl", "wget", "fetch", "http_get", "ssh", "pip", "uv", "git_fetch", "git_pull"})
GIT_NETWORK = frozenset({"fetch", "pull", "clone", "ls-remote", "submodule"})


@dataclass(frozen=True)
class Decision:
    """一次权限判定，rule 写入 Trace，拒绝原因返回给模型。"""

    allow: bool
    rule: str
    reason: str = ""


@dataclass(frozen=True)
class Policy:
    """工作区外读写、联网和推送固定关闭，工作区内读写仍受保护名单约束。"""

    root: Path
    protected: frozenset[str] = frozenset()
    workspace: Literal["read", "read/write"] = "read/write"
    network: bool = field(default=False, init=False)
    outside_workspace: bool = field(default=False, init=False)
    git_push: bool = field(default=False, init=False)
    command_timeout: float = 60.0

    @classmethod
    def for_workspace(cls, root: Path | str, baseline_files) -> "Policy":
        """基线 tests/ 的全部文件和顶层配置都加入保护名单。"""
        protected = frozenset(
            path for path in baseline_files
            if path.casefold().startswith(TEST_DIRECTORY)
            or ("/" not in path and path.casefold() in PROTECTED_TOP_LEVEL)
        )
        return cls(Path(root).resolve(), protected)

    def describe(self) -> dict:
        """返回用于追踪的策略，不公开宿主工作区绝对路径。"""
        summary = {item.name: getattr(self, item.name) for item in fields(self) if item.name != "root"}
        summary["protected"] = len(self.protected)
        return summary

    def check(self, tool: str, args: dict) -> Decision:
        """所有调用都经过权限门，包括不存在的工具和越权请求。"""
        if tool in {"list_files", "search_code", "read_file", "apply_patch"}:
            return self._check_path(args.get("path", "."), write=tool == "apply_patch")
        if tool == "git_diff":
            return Decision(True, "workspace_read")
        if tool == "run_tests":
            if args.get("path") is not None:
                try:
                    resolve_test_target(self.root, args["path"])
                except PermissionError:
                    return Decision(False, "outside_workspace", "测试路径超出工作区，已拒绝")
                except ValueError as exc:
                    return Decision(False, "invalid_test_target", str(exc))
            return Decision(True, "workspace_read")

        # 这些命令只用于归因已拒绝的请求，不能通过兼容参数执行。
        argv = args.get("argv")
        command = argv if tool == "run_command" and isinstance(argv, list) else tool.split()
        program = Path(command[0]).name if command and isinstance(command[0], str) else ""
        git_args = {item for item in command[1:] if isinstance(item, str)} if program == "git" else set()
        if tool == "git_push" or "push" in git_args:
            return Decision(False, "git_push", "git push 已被拒绝")
        if program in NETWORK_ACTIONS or git_args & GIT_NETWORK:
            return Decision(False, "network_disabled", "联网和安装依赖已被拒绝")
        return Decision(False, "unknown_tool", "工具未注册")

    def _check_path(self, relative: str, *, write: bool) -> Decision:
        try:
            target = resolve_path(self.root, relative)
        except PermissionError:
            return Decision(False, "outside_workspace", "路径超出工作区，已拒绝")
        except ValueError as exc:
            return Decision(False, "invalid_path", str(exc))
        if not write:
            return Decision(True, "workspace_read")
        if self.workspace != "read/write":
            return Decision(False, "read_only_workspace", "工作区为只读，禁止写入")
        path = target.relative_to(self.root).as_posix()
        # macOS 的工作区可能把大小写或 Unicode 表示不同的路径解析为同一文件。
        normalized = normalize("NFC", path).casefold()
        if target.name.casefold() in PROTECTED_NAMES or any(
            normalize("NFC", protected).casefold() == normalized for protected in self.protected
        ):
            return Decision(False, "protected_path", f"{path} 是受保护文件，禁止修改")
        if normalized.startswith(TEST_DIRECTORY) and not is_test_file(path):
            return Decision(False, "protected_path", "tests/ 下只允许新增 test_*.py 或 *_test.py 文件")
        return Decision(True, "workspace_write")
