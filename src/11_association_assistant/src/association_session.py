"""用 SQLite 保存结构化会话状态和教程进度。"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from association_memory import LANGUAGES, Language

STATE_VERSION = 1
CHECKPOINT_VERSION = 1


@dataclass(frozen=True)
class TutorialCheckpoint:
    """记录教程已选的语言及恢复时要执行的步骤。"""

    language: Language
    next_step: Literal[2] = 2
    version: int = CHECKPOINT_VERSION


@dataclass
class SessionState:
    """同一用户、会话和项目的状态；轮次由存储层递增。"""

    turn_count: int = 0
    last_example_language: Language | None = None
    checkpoint: TutorialCheckpoint | None = None
    version: int = STATE_VERSION

    def _validate(self) -> None:
        if self.version != STATE_VERSION:
            raise ValueError("不支持的 Session 状态版本")
        if type(self.turn_count) is not int or self.turn_count < 0:
            raise ValueError("无效的 Session 轮次")
        if self.last_example_language is not None and self.last_example_language not in LANGUAGES:
            raise ValueError("无效的 Session 示例语言")
        if self.checkpoint is not None:
            if self.checkpoint.version != CHECKPOINT_VERSION:
                raise ValueError("不支持的 checkpoint 版本")
            if self.checkpoint.language not in LANGUAGES or self.checkpoint.next_step != 2:
                raise ValueError("无效的教程 checkpoint")


class SessionStore:
    """每个实例持有一个 SQLite 连接，使用完毕后调用 close。"""

    def __init__(self, path: str | Path) -> None:
        self._conn = sqlite3.connect(path)
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS association_session (
                user_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                project_id TEXT NOT NULL,
                state_version INTEGER NOT NULL,
                turn_count INTEGER NOT NULL,
                last_example_language TEXT,
                checkpoint_language TEXT,
                checkpoint_step INTEGER,
                checkpoint_version INTEGER,
                PRIMARY KEY (user_id, session_id, project_id)
            )
        """)

    @contextmanager
    def turn(self, user_id: str, session_id: str, project_id: str | None) -> Iterator[SessionState]:
        """加载并更新当前轮次；异常或未知版本会回滚整轮。"""
        if project_id == "":
            raise ValueError("项目 ID 不能为空；无项目使用 None")
        key = (user_id, session_id, project_id or "")
        # 先锁定写事务，避免两个进程读到同一轮状态后互相覆盖。
        self._conn.execute("BEGIN IMMEDIATE")
        with self._conn:
            state = self._load(key)
            state._validate()
            turn_count = state.turn_count
            yield state
            state.turn_count = turn_count + 1
            state._validate()
            checkpoint = state.checkpoint
            self._conn.execute(
                """
                INSERT INTO association_session (
                    user_id, session_id, project_id, state_version, turn_count,
                    last_example_language, checkpoint_language, checkpoint_step, checkpoint_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, session_id, project_id) DO UPDATE SET
                    state_version=excluded.state_version,
                    turn_count=excluded.turn_count,
                    last_example_language=excluded.last_example_language,
                    checkpoint_language=excluded.checkpoint_language,
                    checkpoint_step=excluded.checkpoint_step,
                    checkpoint_version=excluded.checkpoint_version
                """,
                (
                    *key, state.version, state.turn_count, state.last_example_language,
                    checkpoint.language if checkpoint else None,
                    checkpoint.next_step if checkpoint else None,
                    checkpoint.version if checkpoint else None,
                ),
            )

    def _load(self, key: tuple[str, str, str]) -> SessionState:
        row = self._conn.execute(
            """
            SELECT state_version, turn_count, last_example_language,
                   checkpoint_language, checkpoint_step, checkpoint_version
            FROM association_session WHERE user_id=? AND session_id=? AND project_id=?
            """,
            key,
        ).fetchone()
        if row is None:
            return SessionState()
        version, count, last_language, language, next_step, checkpoint_version = row
        checkpoint = None
        if (language, next_step, checkpoint_version) != (None, None, None):
            checkpoint = TutorialCheckpoint(language, next_step, checkpoint_version)
        return SessionState(count, last_language, checkpoint, version)

    def close(self) -> None:
        """关闭数据库连接。"""
        self._conn.close()
