"""复现几天后改变学习偏好的冲突实验。"""

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from association_learning_assistant.memory import MemoryStore


def test_preference_conflict_persists_and_only_returns_active(tmp_path):
    path = tmp_path / "memory.db"
    key = "learning_style"
    first_day = datetime(2026, 11, 25, tzinfo=timezone(timedelta(hours=8)))
    later_day = first_day + timedelta(days=3)
    store = MemoryStore(path)
    assert store.active(key) is None

    video = store.remember(key, "video_tutorials", updated_at=first_day)
    assert video.kind == "preference"
    assert video.updated_at == first_day.astimezone(timezone.utc)
    assert video.updated_at.tzinfo is timezone.utc
    assert video.active and video.supersedes is None

    project = store.remember(key, "project_based", updated_at=later_day)
    reopened = MemoryStore(path)
    assert reopened.active(key) == project
    assert project.active and project.supersedes == video.id
    assert reopened.history(key) == [replace(video, active=False), project]
    assert reopened.remember(key, "project_based", updated_at=later_day) == project
    assert len(reopened.history(key)) == 2

    reaffirmed = reopened.remember(key, "project_based", updated_at=later_day + timedelta(days=1))
    assert reaffirmed.id == project.id
    assert reaffirmed.updated_at > project.updated_at
    with pytest.raises(ValueError, match="时间必须晚于"):
        reopened.remember(key, "video_tutorials", updated_at=later_day)
    assert reopened.history(key) == [replace(video, active=False), reaffirmed]
