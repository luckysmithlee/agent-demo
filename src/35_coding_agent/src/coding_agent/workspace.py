"""工作区路径边界、忽略缓存的快照，以及供验收使用的 diff。"""

from __future__ import annotations

import difflib
import os
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

# 这些目录和文件由工具自动生成，不属于代码改动，快照和 diff 一律跳过
IGNORED_DIRS = frozenset({"__pycache__", ".pytest_cache", ".venv", ".git", ".ruff_cache", ".mypy_cache"})
IGNORED_NAMES = frozenset({".ds_store"})
IGNORED_SUFFIXES = (".pyc", ".pyo")
MAX_FILE_BYTES = 64 * 1024


def resolve_path(root: Path, relative: str) -> Path:
    """把工具传入的相对路径解析为工作区内的绝对路径。

    路径必须相对工作区，不能包含父目录、链接或快照忽略的元数据。
    """
    if not isinstance(relative, str) or not relative or "\0" in relative:
        raise ValueError("路径必须是非空字符串")
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts:
        raise PermissionError("路径必须相对于工作区")
    target = root
    for part in path.parts:
        target /= part
        if part.casefold() in IGNORED_DIRS or _ignored(target) or target.is_symlink():
            raise PermissionError("不可访问符号链接、缓存或 Git 元数据")
    return target


def _ignored(path: Path) -> bool:
    return path.name.casefold() in IGNORED_NAMES or path.suffix.casefold() in IGNORED_SUFFIXES


def resolve_test_target(root: Path, selector: str) -> str:
    """规范化 tests/ 内的文件、目录或 pytest 节点，保留可选的 :: 限定符。"""
    if not isinstance(selector, str) or "\0" in selector:
        raise ValueError("测试路径必须是有效字符串")
    path, separator, node = selector.partition("::")
    target = resolve_path(root, path)
    relative = target.relative_to(root)
    if not relative.parts or relative.parts[0] != "tests" or (separator and not node):
        raise ValueError("请指定 tests/ 内的测试文件、目录或节点")
    return f"{relative.as_posix()}{separator}{node}"


def snapshot(root: Path | str) -> dict[str, bytes]:
    """返回 {相对 POSIX 路径: 文件内容}，跳过缓存目录、字节码文件和符号链接。"""
    workspace = Workspace(root)
    return {path: workspace.resolve(path).read_bytes() for path in workspace.files()}


def is_test_file(path: str) -> bool:
    """pytest 默认收集 test_*.py 和 *_test.py；验收用它区分新测试和其他新文件。"""
    name = Path(path).name
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test"))


def copy_tree(source: Path | str, target: Path | str, ignore=None) -> None:
    """复制普通文件和目录，防止把链接指向的外部内容复制进工作区。"""
    def skip(directory: str, names: list[str]) -> list[str]:
        skipped = set(ignore(directory, names)) if ignore else set()
        for name in names:
            entry = Path(directory) / name
            mode = entry.lstat().st_mode
            if name.casefold() in IGNORED_DIRS or _ignored(entry) or not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                skipped.add(name)
        return sorted(skipped)
    shutil.copytree(source, target, ignore=skip, symlinks=True)


class Workspace:
    """Agent 唯一可以读写的目录；所有工具路径都先经 resolve_path 检查边界。"""

    def __init__(self, root: Path | str):
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            raise NotADirectoryError("工作区必须是已存在的目录")

    def resolve(self, relative: str) -> Path:
        """返回工作区内的绝对路径；越界时抛出 PermissionError。"""
        return resolve_path(self.root, relative)

    def relative(self, target: Path) -> str:
        """把工作区内的绝对路径转回相对 POSIX 路径，供展示和写 Trace。"""
        return target.relative_to(self.root).as_posix()

    def files(self, relative: str = ".") -> list[str]:
        """列出目录内全部普通文件的相对路径（含子目录），跳过缓存和符号链接。"""
        target = self.resolve(relative)
        if not target.is_dir():
            raise NotADirectoryError("只能列出目录")
        files = []
        for directory, subdirs, names in os.walk(target):
            subdirs[:] = [name for name in subdirs if name.casefold() not in IGNORED_DIRS and not _ignored(Path(name))]
            for name in names:
                path = Path(directory) / name
                if name.casefold() not in IGNORED_DIRS and not _ignored(path) and stat.S_ISREG(path.lstat().st_mode):
                    files.append(self.relative(path))
        return sorted(files)

    def read_text(self, relative: str) -> str:
        """按原始换行读取 UTF-8 文本；不存在、非常规文件或超限时抛出 ValueError。"""
        target = self.resolve(relative)
        if not target.is_file():
            raise ValueError(f"{relative} 不是已存在的普通文件")
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                raise ValueError(f"{relative} 不是普通文件")
            data = file.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise ValueError(f"{relative} 超过 {MAX_FILE_BYTES // 1024} KiB")
        try:
            return data.decode("utf-8")
        except UnicodeError as exc:
            raise ValueError(f"{relative} 不是有效的 UTF-8 文本") from exc

    def write_text(self, relative: str, content: str) -> None:
        """原子写入：先写到同目录临时文件再替换，失败时保留上一版内容。"""
        target = self.resolve(relative)
        data = content.encode("utf-8")
        if len(data) > MAX_FILE_BYTES:
            raise ValueError(f"写入内容超过 {MAX_FILE_BYTES // 1024} KiB")
        # 独占创建同目录临时文件，避免覆盖已有文件或跟随链接。
        temporary = None
        try:
            with NamedTemporaryFile(dir=target.parent, prefix=".coding-agent-", delete=False) as file:
                temporary = Path(file.name)
                file.write(data)
            temporary.replace(target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


@dataclass(frozen=True)
class FileChange:
    """一个文件相对基线的变化：status 为 added / removed / modified，行数按 diff 统计。"""

    path: str
    status: str
    added: int
    removed: int


@dataclass(frozen=True)
class Diff:
    """基线与当前工作区的差异，patch 是可读的 unified diff 文本。"""

    changes: tuple[FileChange, ...]
    patch: str

    def changes_with(self, status: str) -> list[FileChange]:
        return [change for change in self.changes if change.status == status]


def diff_snapshots(before: dict[str, bytes], after: dict[str, bytes]) -> Diff:
    """逐文件比较两份快照；新增和删除分别当作与空文件比较。"""
    changes: list[FileChange] = []
    patch: list[str] = []
    for path in sorted(before.keys() | after.keys()):
        old, new = before.get(path, b""), after.get(path, None)
        if new is None:
            status, new = "removed", b""
        elif path not in before:
            status = "added"
        elif new == old:
            continue
        else:
            status = "modified"
        old_lines = _diff_lines(old)
        new_lines = _diff_lines(new)
        delta = list(difflib.unified_diff(old_lines, new_lines, f"a/{path}", f"b/{path}"))
        # 只排除开头的两个文件头，源码本身也可能以 ++ 或 -- 开头。
        added = sum(line.startswith("+") for line in delta[2:])
        removed = sum(line.startswith("-") for line in delta[2:])
        changes.append(FileChange(path, status, added, removed))
        patch.extend(delta)
    return Diff(tuple(changes), "".join(patch))


def _diff_lines(data: bytes) -> list[str]:
    """按行拆分供 difflib 比较；末尾缺少换行时补上，保证 patch 的每一行都完整。

    因此“文件末尾有没有换行”这种差异不会体现在 patch 和行数里。
    """
    lines = data.decode("utf-8", errors="replace").splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    return lines
