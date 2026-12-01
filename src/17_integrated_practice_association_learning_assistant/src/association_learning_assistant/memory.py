"""持久化学习偏好，保留替换记录供实验检查。"""

import sqlite3
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class Memory:
    """一条偏好记录，supersedes 指向同一偏好键的上一条记录。"""

    id: int
    kind: Literal["preference"]
    key: str
    value: str
    updated_at: datetime
    active: bool
    supersedes: int | None


_SELECT = "SELECT id, key, value, updated_at, active, supersedes FROM preference"
_SELECT_ACTIVE = _SELECT + " WHERE key = ? AND active = 1"


def _memory(row: tuple[int, str, str, str, int, int | None]) -> Memory:
    record_id, key, value, updated_at, active, supersedes = row
    return Memory(record_id, "preference", key, value, datetime.fromisoformat(updated_at), bool(active), supersedes)


class MemoryStore:
    """在指定的 SQLite 文件中保存一个用户的偏好。"""

    def __init__(self, path: Path) -> None:
        self.path = path.absolute()
        with closing(sqlite3.connect(self.path)) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS preference (
                    id INTEGER PRIMARY KEY,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    active INTEGER NOT NULL CHECK (active IN (0, 1)),
                    supersedes INTEGER
                );
                CREATE UNIQUE INDEX IF NOT EXISTS active_preference ON preference(key) WHERE active = 1;
            """)

    def remember(self, key: str, value: str, *, updated_at: datetime) -> Memory:
        """更新偏好；同值沿用记录，过往时间或同时刻的冲突会引发 ValueError。"""
        if not key.strip() or not value.strip():
            raise ValueError("偏好键和值不能为空。")
        if updated_at.utcoffset() is None:
            raise ValueError("更新时间必须包含时区。")
        updated_at = updated_at.astimezone(timezone.utc)

        with closing(sqlite3.connect(self.path)) as conn, conn:
            # 在读取当前偏好前锁定写事务，避免并发替换时产生两条有效记录。
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(_SELECT_ACTIVE, (key,)).fetchone()
            supersedes = None
            if row is not None:
                current = _memory(row)
                if updated_at < current.updated_at or (updated_at == current.updated_at and value != current.value):
                    raise ValueError("偏好替换的时间必须晚于当前有效记录。")
                if value == current.value:
                    if updated_at > current.updated_at:
                        conn.execute(
                            "UPDATE preference SET updated_at = ? WHERE id = ?", (updated_at.isoformat(), current.id)
                        )
                    return replace(current, updated_at=updated_at)
                supersedes = current.id
                conn.execute("UPDATE preference SET active = 0 WHERE id = ?", (supersedes,))
            cursor = conn.execute(
                "INSERT INTO preference(key, value, updated_at, active, supersedes) VALUES (?, ?, ?, 1, ?)",
                (key, value, updated_at.isoformat(), supersedes),
            )
            assert cursor.lastrowid is not None
            return Memory(cursor.lastrowid, "preference", key, value, updated_at, True, supersedes)

    def active(self, key: str) -> Memory | None:
        """读取当前有效偏好；还没有该键时返回 None。"""
        with closing(sqlite3.connect(self.path)) as conn:
            row = conn.execute(_SELECT_ACTIVE, (key,)).fetchone()
            return _memory(row) if row is not None else None

    def history(self, key: str) -> list[Memory]:
        """按替换顺序读取指定键的全部记录，用于追溯。"""
        with closing(sqlite3.connect(self.path)) as conn:
            rows = conn.execute(_SELECT + " WHERE key = ? ORDER BY id", (key,))
            return [_memory(row) for row in rows]
