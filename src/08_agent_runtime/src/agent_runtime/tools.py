"""受限目录内的笔记检索、阅读与学习卡片写入。"""

import os
import stat
import uuid
from pathlib import Path


class NoteTools:
    """读取 notes_dir 中的 Markdown 笔记，只在 workspace 内新建报告。"""

    def __init__(self, notes_dir: Path | str, workspace: Path | str):
        self.notes_dir = Path(notes_dir).resolve()
        self.workspace = Path(workspace).resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self._notes_fd = os.open(self.notes_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self._workspace_fd = os.open(self.workspace, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self._temp_prefix = ".agent-runtime-" + uuid.uuid4().hex

    def __del__(self):
        for attr in ("_notes_fd", "_workspace_fd"):
            fd = getattr(self, attr, None)
            if fd is not None:
                os.close(fd)

    @staticmethod
    def _name(value: str) -> str:
        if not value or value in {".", ".."} or "/" in value or "\\" in value or "\x00" in value:
            raise ValueError("名称必须是单个文件名")
        return value

    @staticmethod
    def _check_directory(path: Path, fd: int) -> None:
        current = os.stat(path, follow_symlinks=False)
        held = os.fstat(fd)
        if not stat.S_ISDIR(current.st_mode) or (current.st_dev, current.st_ino) != (held.st_dev, held.st_ino):
            raise ValueError("授权目录已变更")

    def _read(self, name: str) -> str:
        name = self._name(name)
        self._check_directory(self.notes_dir, self._notes_fd)
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self._notes_fd)
        with os.fdopen(fd, encoding="utf-8") as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                raise ValueError("笔记不是普通文件")
            return file.read(30000)

    def search_notes(self, query: str) -> str:
        """按不区分大小写的子串搜索文件名和笔记内容。"""
        self._check_directory(self.notes_dir, self._notes_fd)
        matches = []
        for name in sorted(os.listdir(self._notes_fd)):
            if not name.endswith(".md"):
                continue
            try:
                content = self._read(name)
            except (OSError, ValueError):
                continue
            if query.casefold() in (name + content).casefold():
                matches.append(name)
        return "\n".join(matches) or "未找到匹配笔记"

    def read_note(self, note_id: str) -> str:
        """根据搜索返回的文件名读取笔记。"""
        return self._read(note_id)

    def cleanup(self) -> None:
        """清理当前工具实例因超时中断而残留的临时文件。"""
        for name in os.listdir(self._workspace_fd):
            if name.startswith(self._temp_prefix):
                try:
                    os.unlink(name, dir_fd=self._workspace_fd)
                except FileNotFoundError:
                    pass

    def save_report(self, title: str, content: str) -> str:
        """先写临时文件，再通过独占硬链接提交，避免覆盖和不完整报告。"""
        title = self._name(title)
        name = title if title.endswith(".md") else title + ".md"
        self._check_directory(self.workspace, self._workspace_fd)
        temp_name = self._temp_prefix + "-" + uuid.uuid4().hex
        fd = os.open(temp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=self._workspace_fd)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write(content)
            self._check_directory(self.workspace, self._workspace_fd)
            os.link(temp_name, name, src_dir_fd=self._workspace_fd, dst_dir_fd=self._workspace_fd, follow_symlinks=False)
        finally:
            os.unlink(temp_name, dir_fd=self._workspace_fd)
        return name
