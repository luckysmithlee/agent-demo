"""验证活动场景触发、按需读取的 Skill 资料以及计数口径。"""

from event_practice import skill


def test_activity_request_loads_skill_and_its_linked_files():
    loaded = skill.load_event_skill("帮我策划一次 100 人分享会")

    assert loaded is not None
    assert loaded.name == "event-planning"
    for path in ("references/budget.md", "references/venue.md", "templates/plan.md"):
        assert path in loaded.instructions
        assert (loaded.root / path).read_text(encoding="utf-8").strip()
    assert skill.load_event_skill("解释归并排序") is None


def test_evaluate_trigger_precision_and_recall():
    report = skill.evaluate_triggers()

    assert report["trigger_counts"] == {"tp": 4, "fp": 0, "fn": 0, "tn": 4}
    assert report["trigger_precision"] == report["trigger_recall"] == 1.0


def test_trigger_metrics_distinguish_false_positives_and_false_negatives():
    report = skill.evaluate_triggers([
        ("帮我策划一次 100 人分享会", True),
        ("解释一下协会活动策划这个岗位", False),
        ("帮协会写一份线下分享会方案", True),
        ("帮协会安排一下 30 人的技术聚会", True),
        ("解释归并排序", False),
    ])

    assert report["trigger_counts"] == {"tp": 1, "fp": 1, "fn": 2, "tn": 1}
    assert report["trigger_precision"] == 1 / 2
    assert report["trigger_recall"] == 1 / 3


def test_zero_denominators_in_trigger_metrics():
    report = skill.evaluate_triggers([("解释归并排序", False)])

    assert report["trigger_precision"] == report["trigger_recall"] == 0.0
