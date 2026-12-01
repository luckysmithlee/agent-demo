import sqlite3
from contextlib import closing

import pytest

from association_session import SessionState, SessionStore, TutorialCheckpoint


def test_session_resumes_saved_checkpoint_in_the_same_scope(tmp_path):
    path = tmp_path / "session.db"
    checkpoint = TutorialCheckpoint("TypeScript")
    with closing(SessionStore(path)) as store:
        with store.turn("alice", "team", "docs") as state:
            assert state == SessionState()
            state.last_example_language = "TypeScript"
            state.checkpoint = checkpoint

    with closing(SessionStore(path)) as store:
        for scope in (
            ("alice", "other", "docs"), ("bob", "team", "docs"), ("alice", "team", None),
        ):
            with store.turn(*scope) as state:
                assert state == SessionState()
        with store.turn("alice", "team", "docs") as state:
            assert state == SessionState(1, "TypeScript", checkpoint)
            state.checkpoint = None

    with closing(SessionStore(path)) as store:
        with store.turn("alice", "team", "docs") as state:
            assert state == SessionState(2, "TypeScript")


def test_failed_turn_leaves_previous_state(tmp_path):
    with closing(SessionStore(tmp_path / "session.db")) as store:
        with store.turn("alice", "team", None) as state:
            state.checkpoint = TutorialCheckpoint("Python")

        with pytest.raises(RuntimeError, match="执行失败"):
            with store.turn("alice", "team", None) as state:
                state.checkpoint = None
                raise RuntimeError("执行失败")

        with store.turn("alice", "team", None) as state:
            assert state == SessionState(1, checkpoint=TutorialCheckpoint("Python"))


@pytest.mark.parametrize(
    ("update", "error"),
    [
        ("UPDATE association_session SET state_version = 99", "Session 状态版本"),
        ("UPDATE association_session SET checkpoint_version = 99", "checkpoint 版本"),
    ],
)
def test_unknown_version_leaves_database_untouched(tmp_path, update, error):
    path = tmp_path / "session.db"
    with closing(SessionStore(path)) as store:
        with store.turn("alice", "team", None) as state:
            state.checkpoint = TutorialCheckpoint("Python")

        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute(update)
            before = conn.execute("SELECT * FROM association_session").fetchall()

        with pytest.raises(ValueError, match=error):
            with store.turn("alice", "team", None):
                pytest.fail("未知版本不应进入当前轮次")

        with closing(sqlite3.connect(path)) as conn:
            assert conn.execute("SELECT * FROM association_session").fetchall() == before
