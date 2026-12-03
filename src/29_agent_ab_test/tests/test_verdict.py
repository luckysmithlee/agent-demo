"""判定规则测试：质量提升、成本、延迟和人工偏好分别如何影响结论。"""

from agent_ab_test.verdict import decide


def _report(quality_gain: float, success_delta: float, cost_ratio: float, latency_ratio: float) -> dict:
    single = {"citation_accuracy": 0.70, "success_rate": 0.80, "cost_mean": 0.001, "latency_p95": 10.0}
    multi = {
        "citation_accuracy": 0.70 + quality_gain,
        "success_rate": 0.80 + success_delta,
        "cost_mean": 0.001 * cost_ratio,
        "latency_p95": 10.0 * latency_ratio,
    }
    return {
        "metrics": {"single": single, "multi": multi},
        "ratios": {"cost_ratio": cost_ratio, "latency_p95_ratio": latency_ratio},
    }


def test_pending_when_no_human_votes() -> None:
    verdict = decide(_report(0.10, 0.0, 1.5, 1.5), None)
    assert verdict["verdict"] == "pending_human"


def test_keep_when_quality_and_human_preference_pass() -> None:
    verdict = decide(_report(0.10, 0.0, 1.5, 1.5), {"multi_win_rate": 0.6, "decisive_votes": 10})
    assert verdict["verdict"] == "keep"


def test_drop_when_human_prefers_single_agent() -> None:
    verdict = decide(_report(0.10, 0.0, 1.5, 1.5), {"multi_win_rate": 0.4, "decisive_votes": 10})
    assert verdict["verdict"] == "drop"


def test_drop_when_quality_gain_is_too_small() -> None:
    verdict = decide(_report(0.01, 0.0, 1.5, 1.5), {"multi_win_rate": 0.9, "decisive_votes": 10})
    assert verdict["verdict"] == "drop"


def test_drop_when_cost_is_too_high() -> None:
    verdict = decide(_report(0.10, 0.0, 3.0, 1.5), {"multi_win_rate": 0.9, "decisive_votes": 10})
    assert verdict["verdict"] == "drop"


def test_exact_fraction_gain_meets_threshold() -> None:
    # 33/60 → 36/60 的提升按浮点相减是 0.0499…，只有精确分数路径能判定达到 5% 阈值。
    report = _report(0.0, 0.0, 1.5, 1.5)
    report["metrics"]["single"].update(
        citation_accuracy=33 / 60, citation_supported_facts=33, citation_facts_total=60,
    )
    report["metrics"]["multi"].update(
        citation_accuracy=36 / 60, citation_supported_facts=36, citation_facts_total=60,
    )
    verdict = decide(report, {"multi_win_rate": 0.6, "decisive_votes": 10})
    assert verdict["verdict"] == "keep"


def test_drop_when_a_ratio_is_missing() -> None:
    # 比值缺失不能当作通过，否则与“任何一项不满足就不保留”矛盾。
    for missing in ("cost_ratio", "latency_p95_ratio"):
        report = _report(0.10, 0.0, 1.5, 1.5)
        report["ratios"][missing] = None
        verdict = decide(report, {"multi_win_rate": 0.9, "decisive_votes": 10})
        assert verdict["verdict"] == "drop", missing
