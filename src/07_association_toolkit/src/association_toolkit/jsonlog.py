"""结构化 JSON 日志：每次工具调用、审批申请和审批决定各写一行 JSON。

与 ``print`` 相比，JSON 日志能被 jq / grep 直接筛选，也便于后续接入日志后端。
本模块只负责"把一条记录写成一行 JSON"，不依赖 logging 模块，避免与业务日志的
格式器、处理器互相干扰。
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now() -> datetime:
    """带时区的当前 UTC 时间；统一用 UTC 避免跨机器比较日志时出现时区歧义。"""
    return datetime.now(timezone.utc)


class JsonLogger:
    """记录 JSON 事件；可同时追加到 JSONL 文件或转发给其他 sink。

    所有记录保存在 ``records`` 中供测试断言；``path`` 非空时逐行追加到文件，每行一个
    JSON 对象。``clock`` 可注入，让评测里的时间戳可复现。

    ``json.dumps(default=str)``：datetime 等无法直接序列化的值会被转成字符串。这样
    日志不会因为某个字段的类型而让工具调用失败，但也意味着调用方应尽量传入已经
    ``model_dump(mode="json")`` 的数据，保持日志格式稳定。
    """

    def __init__(
        self,
        path: Path | None = None,
        *,
        clock: Callable[[], datetime] = utc_now,
        sink: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._path = Path(path) if path is not None else None
        self._clock = clock
        self._sink = sink
        self._records: list[dict[str, Any]] = []

    @property
    def path(self) -> Path | None:
        return self._path

    @property
    def records(self) -> list[dict[str, Any]]:
        """本进程写出的全部记录（深拷贝，修改返回值不会影响内部状态）。"""
        return copy.deepcopy(self._records)

    def log(self, event: str, /, **fields: Any) -> dict[str, Any]:
        """写入一条事件并返回记录。``event`` 区分记录类型，其余字段原样写入。

        记录先序列化再反解析后保存：``records`` 里的内容与文件中的每一行完全一致，
        datetime 等已经是字符串，测试和审计拿到的是同一份视图。
        """
        line = json.dumps(
            {"ts": self._clock().isoformat(), "event": event, **fields},
            ensure_ascii=False,
            default=str,
        )
        record: dict[str, Any] = json.loads(line)
        self._records.append(record)
        if self._path is not None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        if self._sink is not None:
            self._sink(copy.deepcopy(record))
        return record

    def lines(self) -> list[str]:
        """把本进程记录重新序列化成文本行，便于在终端展示。"""
        return [json.dumps(record, ensure_ascii=False, default=str) for record in self._records]


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """读取 JSONL 文件；空行跳过。用于在演示结束后回放日志。"""
    records: list[dict[str, Any]] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records
