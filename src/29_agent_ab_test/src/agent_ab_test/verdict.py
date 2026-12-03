"""按预设阈值判定是否保留多 Agent 的复杂度。

判定原则：多 Agent 必须在引用准确性上带来最小可感知提升，成功率不下降，
成本和 P95 延迟不超过单 Agent 的两倍，并且人工盲票胜率超过 50%。
任何一项不满足就不保留；人工票未完成时只给“待人工确认”，不提前保留。
成本或 P95 延迟比无法计算（数据缺失）时同样视为不满足，不按通过处理。
"""

from __future__ import annotations

from fractions import Fraction

THRESHOLDS = {
    "quality_gain_min": 0.05,
    "success_delta_min": 0.0,
    "cost_ratio_max": 2.0,
    "latency_p95_ratio_max": 2.0,
    "human_win_rate_min": 0.5,
}


def decide(report: dict, human: dict | None = None) -> dict:
    """返回 keep / drop / pending_human 及逐条理由。"""
    single = report.get("metrics", {}).get("single", {})
    multi = report.get("metrics", {}).get("multi", {})
    if not single or not multi:
        return {"verdict": "insufficient_data", "reasons": ["缺少单 Agent 或多 Agent 的完整结果"], "thresholds": THRESHOLDS}

    quality_gain = multi["citation_accuracy"] - single["citation_accuracy"]
    success_delta = multi["success_rate"] - single["success_rate"]
    cost_ratio = report.get("ratios", {}).get("cost_ratio")
    latency_ratio = report.get("ratios", {}).get("latency_p95_ratio")
    human_win_rate = (human or {}).get("multi_win_rate")
    human_votes = (human or {}).get("decisive_votes", 0)

    # 有精确计数时直接比较分数，避免 0.05 这类阈值被二进制浮点误差判成未达标。
    quality_meets = quality_gain >= THRESHOLDS["quality_gain_min"]
    if all(
        isinstance(metrics.get(key), int)
        for metrics in (single, multi)
        for key in ("citation_supported_facts", "citation_facts_total")
    ) and single["citation_facts_total"] and multi["citation_facts_total"]:
        exact_gain = (
            Fraction(multi["citation_supported_facts"], multi["citation_facts_total"])
            - Fraction(single["citation_supported_facts"], single["citation_facts_total"])
        )
        quality_meets = exact_gain >= Fraction(round(THRESHOLDS["quality_gain_min"] * 100), 100)

    reasons = [
        f"引用准确率：单 Agent {single['citation_accuracy']:.1%}，多 Agent {multi['citation_accuracy']:.1%}，"
        f"提升 {quality_gain:+.1%}（阈值 ≥ {THRESHOLDS['quality_gain_min']:+.0%}）",
        f"成功率：单 Agent {single['success_rate']:.1%}，多 Agent {multi['success_rate']:.1%}，"
        f"变化 {success_delta:+.1%}（阈值 ≥ {THRESHOLDS['success_delta_min']:+.0%}）",
        f"平均成本比：{cost_ratio:.2f}×（阈值 ≤ {THRESHOLDS['cost_ratio_max']:.1f}×）" if cost_ratio is not None else "成本比：无数据",
        f"P95 延迟比：{latency_ratio:.2f}×（阈值 ≤ {THRESHOLDS['latency_p95_ratio_max']:.1f}×）"
        if latency_ratio is not None else "P95 延迟比：无数据",
    ]

    verdict = "keep"
    if not quality_meets:
        verdict = "drop"
        reasons.append("结论：引用准确率提升不足，不值得增加编排复杂度。")
    elif success_delta < THRESHOLDS["success_delta_min"]:
        verdict = "drop"
        reasons.append("结论：成功率下降，不保留多 Agent。")
    elif cost_ratio is None:
        # 比值缺失说明无法证明达标（例如单 Agent 成本为 0），不能当作通过。
        verdict = "drop"
        reasons.append("结论：成本数据缺失，无法证明成本达标，按不保留处理。")
    elif cost_ratio > THRESHOLDS["cost_ratio_max"]:
        verdict = "drop"
        reasons.append("结论：成本超过单 Agent 的两倍，不保留。")
    elif latency_ratio is None:
        verdict = "drop"
        reasons.append("结论：P95 延迟数据缺失，无法证明延迟达标，按不保留处理。")
    elif latency_ratio > THRESHOLDS["latency_p95_ratio_max"]:
        verdict = "drop"
        reasons.append("结论：P95 延迟超过单 Agent 的两倍，不保留。")
    elif human_win_rate is None or human_votes == 0:
        verdict = "pending_human"
        reasons.append("结论：自动指标达标，但人工盲票尚未完成，暂不保留，等待人工确认。")
    elif human_win_rate <= THRESHOLDS["human_win_rate_min"]:
        verdict = "drop"
        reasons.append(f"结论：人工盲票多 Agent 胜率 {human_win_rate:.1%}，未超过 50%，不保留。")
    else:
        reasons.append(f"结论：引用准确率提升达标，人工盲票胜率 {human_win_rate:.1%}，保留多 Agent。")

    return {
        "verdict": verdict,
        "reasons": reasons,
        "thresholds": THRESHOLDS,
        "quality_gain": quality_gain,
        "success_delta": success_delta,
        "cost_ratio": cost_ratio,
        "latency_p95_ratio": latency_ratio,
        "human_win_rate": human_win_rate,
        "human_decisive_votes": human_votes,
    }
