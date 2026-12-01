"""在会话状态之外保存本次任务的 Markdown 产物。"""

from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile


@dataclass
class State:
    """记录当前任务目标、执行阶段和规划天数，随本次运行变化。"""

    goal: str = "生成两周 Python 学习路线"
    phase: str = "collecting_material"
    days: int = 14


class Workspace:
    """把证据、草稿和成稿限制在调用方指定的工作区目录。"""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, name: str) -> Path:
        if name not in {"evidence.md", "draft.md", "final.md"}:
            raise PermissionError("只允许访问本次任务的三个工作区文件")
        target = self.root / name
        # shortcut: 课内工作区由本进程管理，若与不可信进程共享目录，改用目录描述符打开。
        if target.is_symlink():
            raise PermissionError("工作区产物不能是符号链接")
        return target

    def read(self, name: str) -> str:
        """读取指定的 UTF-8 产物，文件尚未生成时抛出 FileNotFoundError。"""
        target = self._path(name)
        if target.exists() and not target.is_file():
            raise ValueError("工作区产物必须是普通文件")
        return target.read_text(encoding="utf-8")

    def write(self, name: str, text: str) -> Path:
        """写入 UTF-8 产物并返回路径，允许重新生成同名文件。"""
        target = self._path(name)
        # 先在同一目录写完整内容，再原子替换旧版本，避免留下半成品。
        with NamedTemporaryFile(dir=self.root, encoding="utf-8", mode="w", delete=False) as file:
            staged = Path(file.name)
            try:
                file.write(text)
                file.close()
                staged.replace(target)
            finally:
                staged.unlink(missing_ok=True)
        return target
