from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from association_memory import MemoryStore, Preference


def test_preferences_persist_with_scope_source_and_expiry(tmp_path):
    path = tmp_path / "memory.db"
    now = datetime(2026, 11, 30, 8, tzinfo=timezone(timedelta(hours=8)))
    utc_now = now.astimezone(timezone.utc)
    ttl = timedelta(seconds=1)
    expires_at = utc_now + ttl
    global_preference = Preference("alice", None, "Python", "explicit_preference", utc_now, None)
    project_preference = Preference(
        "alice", "club", "TypeScript", "project_constraint", utc_now, expires_at
    )

    with closing(MemoryStore(path)) as store:
        assert store.set_preference("alice", None, "Python", "explicit_preference", now=now) == global_preference
        assert store.set_preference(
            "alice", "club", "TypeScript", "project_constraint", now=now, ttl=ttl
        ) == project_preference

    with closing(MemoryStore(path)) as store:
        assert store.get_preference("alice", None, now=expires_at) == global_preference
        assert store.get_preference("alice", "club", now=expires_at - timedelta(microseconds=1)) == (
            project_preference
        )
        assert store.get_preference("alice", "club", now=expires_at) is None
        assert store.get_preference("alice", "other", now=now) is None
        assert store.get_preference("bob", "club", now=now) is None

        edited = store.set_preference("alice", "club", "Python", "memory_edit", now=expires_at)
        assert edited == Preference("alice", "club", "Python", "memory_edit", expires_at, None)
        assert store.get_preference("alice", "club", now=expires_at + ttl) == edited
        assert store.delete_preference("alice", "club") is True
        assert store.delete_preference("alice", "club") is False
        assert store.get_preference("alice", None, now=expires_at) == global_preference


@pytest.mark.parametrize(
    ("project_id", "language", "source"),
    [(None, "free text", "memory_edit"), (None, "Python", "free text"), ("", "Python", "memory_edit")],
)
def test_preferences_reject_unrecognized_values(project_id, language, source):
    now = datetime.now(timezone.utc)
    with closing(MemoryStore(":memory:")) as store:
        with pytest.raises(ValueError):
            store.set_preference("alice", project_id, language, source, now=now)
        assert store.get_preference("alice", None, now=now) is None
