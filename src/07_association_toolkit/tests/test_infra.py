"""基础设施：存储、JSON 日志、审批人。"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from association_toolkit import (
    ApprovalRequest,
    ConsoleApprover,
    JsonFileStore,
    JsonLogger,
    MemoryStore,
    ScriptedApprover,
    StaticApprover,
    read_jsonl,
)

FIXED = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------- Store


def test_memory_store_isolates_callers_with_deep_copies():
    store = MemoryStore({"a": {"nested": [1]}})
    fetched = store.get("a")
    fetched["nested"].append(2)
    assert store.get("a") == {"nested": [1]}

    original = {"n": 1}
    store.set("b", original)
    original["n"] = 99
    assert store.get("b") == {"n": 1}


def test_memory_store_delete_is_idempotent_and_keys_are_sorted():
    store = MemoryStore()
    store.set("z", {}), store.set("a", {})
    store.delete("missing")
    store.delete("z")
    assert store.keys() == ["a"]
    assert store.get("z") is None


def test_json_file_store_round_trips_and_replaces_atomically(tmp_path):
    path = tmp_path / "nested" / "store.json"
    store = JsonFileStore(path)
    assert store.keys() == []

    store.set("k", {"v": "中文", "n": 1})
    assert json.loads(path.read_text(encoding="utf-8")) == {"k": {"v": "中文", "n": 1}}
    assert store.get("k") == {"v": "中文", "n": 1}
    assert not path.with_name("store.json.tmp").exists()  # 临时文件已被原子替换

    store.delete("k")
    assert store.keys() == [] and json.loads(path.read_text(encoding="utf-8")) == {}

    path.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ValueError):
        store.keys()


# ---------------------------------------------------------------- JsonLogger


def test_json_logger_appends_jsonl_and_notifies_sink(tmp_path):
    path = tmp_path / "log.jsonl"
    seen = []
    logger = JsonLogger(path, clock=lambda: FIXED, sink=seen.append)

    logger.log("tool.call", tool="get_room", status="ok", when=FIXED)
    logger.log("approval.decided", decision="approved")

    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert first == {
        "ts": "2026-12-10T09:00:00+00:00", "event": "tool.call", "tool": "get_room",
        "status": "ok", "when": "2026-12-10 09:00:00+00:00",
    }
    assert read_jsonl(path) == logger.records
    assert [record["event"] for record in seen] == ["tool.call", "approval.decided"]


def test_json_logger_records_are_copies():
    logger = JsonLogger(clock=lambda: FIXED)
    logger.log("x", payload={"a": 1})
    logger.records[0]["payload"]["a"] = 2
    assert logger.records[0]["payload"] == {"a": 1}
    assert logger.path is None
    assert json.loads(logger.lines()[0])["event"] == "x"


# ---------------------------------------------------------------- Approver


def _request() -> ApprovalRequest:
    return ApprovalRequest(call_id="c", tool="publish_event", args={}, summary="发布活动")


def test_static_approver_returns_the_same_decision():
    assert StaticApprover("pending").decide(_request()) == "pending"
    assert StaticApprover("rejected").decide(_request()) == "rejected"


def test_scripted_approver_pops_decisions_and_fails_loudly_when_exhausted():
    approver = ScriptedApprover(["approved", "rejected"])
    assert approver.decide(_request()) == "approved"
    assert approver.decide(_request()) == "rejected"
    assert approver.consulted == 2
    with pytest.raises(RuntimeError):
        approver.decide(_request())


@pytest.mark.parametrize(
    "answer, expected",
    [("y", "approved"), (" N ", "rejected"), ("p", "pending"), ("", "pending")],
)
def test_console_approver_maps_answers(monkeypatch, capsys, answer, expected):
    monkeypatch.setattr("builtins.input", lambda prompt: answer)
    approver = ConsoleApprover()
    assert approver.decide(_request()) == expected
    assert "发布活动" in capsys.readouterr().out
    assert approver.history == [("c", expected)]
