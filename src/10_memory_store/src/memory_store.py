"""用 SQLite 保存和读取用户的显式键值记忆。"""

import sqlite3
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Memory:
    """一条文本记忆，由用户 ID 和键共同标识。"""

    user_id: str
    key: str
    value: str


class MemoryStore:
    """每个实例持有一个 SQLite 连接，使用完毕后调用 close。"""

    def __init__(self, path: str | Path = "memory.db") -> None:
        """打开或创建数据库，传入 ':memory:' 时使用内存数据库。"""
        self.conn = sqlite3.connect(path)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS memory (
                user_id TEXT NOT NULL,
                key TEXT NOT NULL,
                value TEXT NOT NULL,
                PRIMARY KEY (user_id, key)
            )
        """)

    def upsert(self, memory: Memory) -> None:
        """写入或覆盖一条记忆，成功后提交，SQLite 错误交给调用方处理。"""
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO memory(user_id, key, value)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id, key) DO UPDATE SET value=excluded.value
                """,
                (memory.user_id, memory.key, memory.value),
            )

    def get(self, user_id: str, key: str) -> str | None:
        """返回该用户键下的文本，缺少记录时返回 None。"""
        row = self.conn.execute(
            "SELECT value FROM memory WHERE user_id=? AND key=?",
            (user_id, key),
        ).fetchone()
        return row[0] if row is not None else None

    def close(self) -> None:
        """关闭数据库连接。"""
        self.conn.close()
