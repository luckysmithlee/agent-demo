"""脚本化工具：按参数生成分块输出；危险工具执行前需要人工审批。

这里不执行真实的文件或代码操作，只模拟工具的输出形状，让面板展示流式过程。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from .agent import RunContext

SAFE = "safe"
DANGEROUS = "dangerous"

# 模拟工作区：data/ 目录的文件清单（名称、大小 KB）和 registrations.csv 的内容
FILES = (("registrations.csv", 1.8), ("notes.md", 0.4), ("budget.xlsx", 12.0))
CSV_LINES = (
    "name,channel,status,checkin",
    "张伟,公众号,confirmed,yes",
    "李娜,朋友圈,confirmed,yes",
    "王强,朋友推荐,confirmed,no",
    "赵敏,公众号,confirmed,yes",
    "刘洋,朋友圈,confirmed,yes",
    "陈静,朋友推荐,confirmed,yes",
    "杨帆,公众号,confirmed,no",
    "周婷,朋友圈,confirmed,no",
)

# 产物文件名只允许这些字符：它会出现在 URL 和下载响应头里
ARTIFACT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def compute_stats() -> dict:
    """由模拟的报名表计算统计数据；报告和 stats.json 都用这一份数字。"""
    rows = [line.split(",") for line in CSV_LINES[1:]]
    total = len(rows)
    checked = sum(1 for row in rows if row[3] == "yes")
    return {
        "total": total,
        "checked_in": checked,
        "attendance_rate": round(checked / total * 100, 1),
        "channels": dict(Counter(row[1] for row in rows)),
    }


def channel_attendance() -> dict[str, tuple[int, int]]:
    """按渠道统计（签到人数, 总人数），供报告建议按实际签到率生成。"""
    counts: dict[str, list[int]] = {}
    for line in CSV_LINES[1:]:
        _, channel, _, checkin = line.split(",")
        bucket = counts.setdefault(channel, [0, 0])
        bucket[1] += 1
        bucket[0] += int(checkin == "yes")
    return {channel: (values[0], values[1]) for channel, values in counts.items()}


def _list_files(args: dict) -> list[str]:
    return [f"{args['path']}{name}\t{size} KB\n" for name, size in FILES]


def _read_file(args: dict) -> list[str]:
    return [line + "\n" for line in CSV_LINES]


def _run_python(args: dict) -> list[str]:
    stats = compute_stats()
    channels = " · ".join(f"{name} {count}" for name, count in stats["channels"].items())
    return [
        f"$ python -c '{args['code'][:30]}…'\n",
        f"报名总数: {stats['total']}\n",
        f"已签到: {stats['checked_in']}\n",
        f"出席率: {stats['attendance_rate']:.1f}%\n",
        f"渠道分布: {channels}\n",
    ]


def _write_file(args: dict) -> list[str]:
    return [f"已写入 {args['path']}（{len(args['content'])} 字符）\n"]


def _save_artifact(ctx: RunContext, args: dict) -> None:
    """write_file 的副作用：把写入内容登记为可下载的产物。"""
    ctx.store.add_artifact(ctx.run_id, args["path"], args["content"])


@dataclass(frozen=True)
class Tool:
    """一个模拟工具。run 返回输出的分块列表，effect 在执行成功后产生副作用。"""

    name: str
    risk: str
    reason: str  # 申请审批时展示的原因
    required: tuple[str, ...]
    run: Callable[[dict], list[str]]
    effect: Callable[[RunContext, dict], None] | None = None
    name_key: str | None = None  # 该参数必须是安全的文件名

    def validate(self, args) -> str | None:
        """返回错误说明，参数合法时返回 None。Edit Action 修改过的参数也要经过这里。"""
        if not isinstance(args, dict):
            return "参数必须是 JSON 对象"
        for key in self.required:
            value = args.get(key)
            if not isinstance(value, str) or not value:
                return f"缺少非空字符串参数 {key}"
        if self.name_key is not None and not ARTIFACT_NAME.match(args[self.name_key]):
            return f"{self.name_key} 只能是当前目录下的文件名（字母、数字、点、下划线、连字符）"
        return None


TOOLS: dict[str, Tool] = {
    tool.name: tool
    for tool in (
        Tool("list_files", SAFE, "", ("path",), _list_files),
        Tool("read_file", SAFE, "", ("path",), _read_file),
        Tool("run_python", DANGEROUS, "执行任意代码，可能产生副作用", ("code",), _run_python),
        Tool("write_file", DANGEROUS, "写入工作区文件", ("path", "content"), _write_file, _save_artifact, "path"),
    )
}
