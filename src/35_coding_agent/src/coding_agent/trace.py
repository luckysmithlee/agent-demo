"""以 JSON Lines 逐条落盘的运行 Trace，每写一条就刷新一次。

先写 Trace 再执行工具：即使进程中途崩溃，已发生的调用也留在文件里，
验收时会因为缺少 run_finished 而判定 Trace 不完整。
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


class TraceError(ValueError):
    """Trace 文件缺失、某行不是 JSON 对象，或缺少基本字段。"""


def utc_now() -> str:
    """返回毫秒精度的 UTC 时间戳，便于按时间排序事件。"""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Trace:
    """为一次运行按顺序编号记录事件，run_id 串联全部事件。"""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.run_id = uuid4().hex
        self._file = self.path.open("a", encoding="utf-8")
        self._seq = 0

    def record(self, event: str, **fields) -> dict:
        """追加一条事件并立即刷新；seq 从 0 起连续递增。"""
        item = {"run_id": self.run_id, "seq": self._seq, "time": utc_now(), "event": event, **fields}
        self._file.write(json.dumps(item, ensure_ascii=False) + "\n")
        self._file.flush()
        self._seq += 1
        return item

    def close(self) -> None:
        self._file.close()


def read_trace(path: Path | str) -> list[dict]:
    """按文件换行读取事件，保留 JSON 字符串中的分隔符；读取失败或记录无效时抛出 TraceError。"""
    file = Path(path)
    events = []
    try:
        with file.open(encoding="utf-8", newline="\n") as source:
            for number, line in enumerate(source, start=1):
                if not line.strip():
                    raise TraceError(f"Trace 第 {number} 行为空")
                try:
                    item = json.loads(line)
                except ValueError as exc:
                    raise TraceError(f"Trace 第 {number} 行不是合法 JSON") from exc
                if not isinstance(item, dict):
                    raise TraceError(f"Trace 第 {number} 行不是 JSON 对象")
                events.append(item)
    except OSError as exc:
        raise TraceError(f"无法读取 Trace：{file}") from exc
    return events


def iter_events(events: list[dict], name: str) -> Iterator[dict]:
    """按出现顺序产出某一种事件。"""
    return (event for event in events if event.get("event") == name)
