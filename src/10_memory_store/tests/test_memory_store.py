from contextlib import closing

from memory_store import Memory, MemoryStore


def test_memory_store_upserts_and_persists_per_user(tmp_path):
    path = tmp_path / "memory.db"
    with closing(MemoryStore(path)) as store:
        assert store.get("alice", "language") is None

        store.upsert(Memory("alice", "language", "English"))
        assert store.get("alice", "language") == "English"
        assert store.get("bob", "language") is None

        store.upsert(Memory("bob", "language", "Français"))
        store.upsert(Memory("alice", "theme", ""))
        store.upsert(Memory("alice", "language", "中文"))

    with closing(MemoryStore(path)) as store:
        assert store.get("alice", "language") == "中文"
        assert store.get("bob", "language") == "Français"
        assert store.get("alice", "theme") == ""
