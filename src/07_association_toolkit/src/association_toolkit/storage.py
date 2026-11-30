"""键值存储：活动草案和幂等记录共用同一套接口。

业务上需要两种持久化程度：测试和评测用进程内的 ``MemoryStore``，演示脚本用落盘的
``JsonFileStore``，让同一幂等键在第二次运行时仍能命中。两者都只存 JSON 可序列化的
字典，这样读写不需要额外的序列化层。
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any, Protocol

JsonObject = dict[str, Any]


class Store(Protocol):
    """最小键值接口。``delete`` 对不存在的键静默返回，调用方无需先判断。"""

    def get(self, key: str) -> JsonObject | None:
        """返回键对应的字典；不存在时返回 None。"""
        ...

    def set(self, key: str, value: JsonObject) -> None:
        """写入或覆盖一个键。"""
        ...

    def delete(self, key: str) -> None:
        """删除键；键不存在时不报错。"""
        ...

    def keys(self) -> list[str]:
        """返回排序后的全部键，便于断言和展示。"""
        ...


class MemoryStore:
    """进程内字典存储。读写都做深拷贝，避免调用方绕过 store 直接改到内部状态。"""

    def __init__(self, initial: dict[str, JsonObject] | None = None) -> None:
        self._data: dict[str, JsonObject] = copy.deepcopy(initial or {})

    def get(self, key: str) -> JsonObject | None:
        value = self._data.get(key)
        return copy.deepcopy(value) if value is not None else None

    def set(self, key: str, value: JsonObject) -> None:
        self._data[key] = copy.deepcopy(value)

    def delete(self, key: str) -> None:
        self._data.pop(key, None)

    def keys(self) -> list[str]:
        return sorted(self._data)


class JsonFileStore:
    """把整个字典持久化为一个 JSON 文件。

    每次读写都重新加载文件：牺牲性能换取跨进程、跨次运行的一致视图，适合学习项目
    和低并发脚本。写入时先写临时文件再 ``os.replace`` 原子替换，避免进程中断留下
    半个 JSON。不支持并发锁，多进程同时写会互相覆盖。
    """

    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    @property
    def path(self) -> Path:
        return self._path

    def get(self, key: str) -> JsonObject | None:
        return self._load().get(key)

    def set(self, key: str, value: JsonObject) -> None:
        data = self._load()
        data[key] = value
        self._save(data)

    def delete(self, key: str) -> None:
        data = self._load()
        data.pop(key, None)
        self._save(data)

    def keys(self) -> list[str]:
        return sorted(self._load())

    def _load(self) -> JsonObject:
        if not self._path.exists():
            return {}
        raw = json.loads(self._path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"{self._path} 的内容不是 JSON 对象")
        return raw

    def _save(self, data: JsonObject) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(self._path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self._path)
