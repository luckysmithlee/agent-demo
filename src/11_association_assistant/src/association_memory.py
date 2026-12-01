"""用 SQLite 保存协会助手的示例语言偏好。"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, get_args

Language = Literal["Python", "TypeScript"]
LANGUAGES = get_args(Language)
PreferenceSource = Literal["explicit_preference", "project_constraint", "memory_edit"]


@dataclass(frozen=True)
class Preference:
    """一条示例语言偏好，project_id 为 None 时适用于该用户的所有项目。"""

    user_id: str
    project_id: str | None
    language: Language
    source: PreferenceSource
    updated_at: datetime
    expires_at: datetime | None


def _project_key(user_id: str, project_id: str | None) -> str:
    """用空串表示全局作用域，避免 SQLite 主键把多个 NULL 当作不同键。"""
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError("用户 ID 必须是非空字符串。")
    if project_id is None:
        return ""
    if not isinstance(project_id, str) or not project_id.strip():
        raise ValueError("项目 ID 必须是非空字符串。")
    return project_id


def _utc(value: datetime) -> datetime:
    """统一时区，让 SQLite 可以按 ISO 时间文本比较到期时间。"""
    if value.utcoffset() is None:
        raise ValueError("时间必须包含时区。")
    return value.astimezone(timezone.utc)


class MemoryStore:
    """每个实例持有一个 SQLite 连接，使用完毕后调用 close。"""

    def __init__(self, path: str | Path = "memory.db") -> None:
        """打开或创建数据库，传入 ':memory:' 时使用内存数据库。"""
        self.conn = sqlite3.connect(path)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS preference (
                user_id TEXT NOT NULL,
                project_id TEXT NOT NULL,
                language TEXT NOT NULL,
                source TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                expires_at TEXT,
                PRIMARY KEY (user_id, project_id)
            )
        """)

    def set_preference(
        self,
        user_id: str,
        project_id: str | None,
        language: Language,
        source: PreferenceSource,
        *,
        now: datetime,
        ttl: timedelta | None = None,
    ) -> Preference:
        """覆盖指定作用域的偏好和来源，非法值或负 TTL 会引发 ValueError。"""
        project_key = _project_key(user_id, project_id)
        if language not in LANGUAGES or source not in get_args(PreferenceSource):
            raise ValueError("示例语言或偏好来源不受支持。")
        if ttl is not None and ttl < timedelta(0):
            raise ValueError("TTL 不能是负数。")

        updated_at = _utc(now)
        expires_at = updated_at + ttl if ttl is not None else None
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO preference(user_id, project_id, language, source, updated_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, project_id) DO UPDATE SET
                    language=excluded.language,
                    source=excluded.source,
                    updated_at=excluded.updated_at,
                    expires_at=excluded.expires_at
                """,
                (
                    user_id, project_key, language, source, updated_at.isoformat(),
                    expires_at.isoformat() if expires_at is not None else None,
                ),
            )
        return Preference(user_id, project_id, language, source, updated_at, expires_at)

    def get_preference(
        self, user_id: str, project_id: str | None, *, now: datetime
    ) -> Preference | None:
        """读取指定作用域的有效偏好，缺少记录或已到期时返回 None。"""
        row = self.conn.execute(
            """
            SELECT language, source, updated_at, expires_at FROM preference
            WHERE user_id=? AND project_id=? AND (expires_at IS NULL OR expires_at>?)
            """,
            (user_id, _project_key(user_id, project_id), _utc(now).isoformat()),
        ).fetchone()
        if row is None:
            return None
        language, source, updated_at, expires_at = row
        return Preference(
            user_id,
            project_id,
            language,
            source,
            datetime.fromisoformat(updated_at),
            datetime.fromisoformat(expires_at) if expires_at is not None else None,
        )

    def delete_preference(self, user_id: str, project_id: str | None) -> bool:
        """删除指定作用域的记录（包括已过期记录），存在记录时返回 True。"""
        with self.conn:
            cursor = self.conn.execute(
                "DELETE FROM preference WHERE user_id=? AND project_id=?",
                (user_id, _project_key(user_id, project_id)),
            )
        return cursor.rowcount == 1

    def close(self) -> None:
        """关闭数据库连接。"""
        self.conn.close()
