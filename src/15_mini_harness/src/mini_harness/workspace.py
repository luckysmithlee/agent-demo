"""工作区文件读写及路径边界。"""

import os
import tempfile
from pathlib import Path

MAX_FILE_BYTES = 16 * 1024


class Workspace:
    """只访问一个已存在的目录，允许根目录内的相对路径。"""

    def __init__(self, root: Path | str):
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            raise NotADirectoryError("工作区必须是已存在的目录")

    def safe_path(self, relative: str) -> Path:
        """解析相对路径与符号链接，越界时抛出 PermissionError。"""
        if not relative or "\0" in relative:
            raise ValueError("文件路径不能为空或包含空字符")
        if Path(relative).is_absolute():
            raise PermissionError("文件路径必须相对于工作区")
        # shortcut: 解析和打开是分开的，共享给不受信任的进程时需改用目录描述符逐级打开。
        try:
            target = (self.root / relative).resolve()
        except RuntimeError as exc:
            raise PermissionError("无法解析文件路径") from exc
        if not target.is_relative_to(self.root):
            raise PermissionError("文件路径超出工作区")
        return target

    def read_file(self, path: str) -> str:
        """读取普通 UTF-8 文件，超过 16 KiB 时拒绝读取。"""
        target = self.safe_path(path)
        if not target.is_file():
            raise ValueError("只能读取已存在的普通文件")
        with target.open("rb") as file:
            data = file.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise ValueError("文件超过 16 KiB")
        return data.decode("utf-8")

    def write_file(self, path: str, content: str) -> str:
        """在已存在的父目录中新建 UTF-8 文件，返回工作区相对路径。"""
        target = self.safe_path(path)
        if target == self.root:
            raise ValueError("写入路径必须指向文件")
        data = content.encode("utf-8")
        if len(data) > MAX_FILE_BYTES:
            raise ValueError("文件超过 16 KiB")
        # 完整写入后以硬链接独占提交，避免覆盖已有文件或暴露写入中的文件。
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".mini-harness-", delete=False) as file:
            staged = Path(file.name)
            try:
                file.write(data)
                file.close()
                os.link(staged, target)
            finally:
                staged.unlink()
        return target.relative_to(self.root).as_posix()
