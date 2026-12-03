"""把实验结果写成可读的 Markdown 报告。"""

from __future__ import annotations

from datetime import datetime

METRIC_LABELS = {
    "success_rate": "成功率",
    "citation_accuracy": "引用准确率",
    "citation_precision": "引用精确率",
    "latency_mean": "平均延迟（秒）",
    "latency_p50": "P50 延迟（秒）",
    "latency_p95": "P95 延迟（秒）",
    "cost_mean": "平均成本（USD）",
    "cost_total": "总成本（USD）",
    "tool_calls_mean": "平均工具调用数",
    "model_calls_mean": "平均模型调用数",
    "total_tokens": "总 token",
}


def _fmt(value: object, key: str) -> str:
    if value is None:
        return "—"
    if key in {"success_rate", "citation_accuracy", "citation_precision"}:
        return f"{value:.1%}"
    if key in {"cost_mean", "cost_total"}:
        return f"{value:.4f}"
    if key in {"latency_mean", "latency_p50", "latency_p95"}:
        return f"{value:.2f}"
    if key in {"tool_calls_mean", "model_calls_mean"}:
        return f"{value:.2f}"
    return f"{value:,}" if isinstance(value, int) else str(value)


def write_markdown(report: dict, path) -> None:
    """生成报告正文，包含指标对照、逐任务结果和判定理由。"""
    single = report.get("metrics", {}).get("single", {})
    multi = report.get("metrics", {}).get("multi", {})
    verdict = report.get("verdict", {})
    human = report.get("human_preference", {})
    lines = [
        "# 单 Agent vs 多 Agent AB Test",
        "",
        f"- 模式：`{report.get('mode')}`",
        f"- 任务数：{report.get('tasks')}，结果行数：{report.get('rows')}",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}",
        "",
        "## 判定",
        "",
        f"**{verdict.get('verdict', 'unknown')}**",
        "",
    ]
    lines.extend(f"- {reason}" for reason in verdict.get("reasons", []))
    lines += ["", "## 指标对照", "", "| 指标 | 单 Agent | 多 Agent | 多 Agent − 单 Agent |", "| --- | ---: | ---: | ---: |"]
    for key, label in METRIC_LABELS.items():
        if key in single and key in multi:
            delta = multi[key] - single[key]
            if key in {"success_rate", "citation_accuracy", "citation_precision"}:
                delta_text = f"{delta:+.1%}"
            elif key in {"cost_mean", "cost_total"}:
                delta_text = f"{delta:+.4f}"
            elif key == "total_tokens":
                delta_text = f"{delta:+,}"
            else:
                delta_text = f"{delta:+.2f}"
            lines.append(f"| {label} | {_fmt(single[key], key)} | {_fmt(multi[key], key)} | {delta_text} |")
    ratios = report.get("ratios", {})
    lines += [
        "",
        f"- 成本比（多 / 单）：{ratios.get('cost_ratio'):.2f}×" if ratios.get("cost_ratio") else "- 成本比：—",
        f"- P95 延迟比（多 / 单）：{ratios.get('latency_p95_ratio'):.2f}×" if ratios.get("latency_p95_ratio") else "- P95 延迟比：—",
        f"- 多 Agent 工具调用总数：{multi.get('tool_calls_total', 0)}，单 Agent：{single.get('tool_calls_total', 0)}",
        f"- 多 Agent 模型调用均值：{multi.get('model_calls_mean', 0):.2f}，单 Agent：{single.get('model_calls_mean', 0):.2f}",
        "",
        "## 指标口径",
        "",
        "- **成功率**：任务完成且结构有效、引用编号全部可解析、每条必答事实都被证据支持、至少引用一个官方域名来源。",
        "- **引用准确率**：任务级事实支持率；每条必答事实必须有一条 claim 命中该事实，且 claim 所引证据片段包含该事实的证据关键词。",
        "- **引用精确率**：被证据支持的必答 claim 数 / 命中必答事实的 claim 数；额外 claim 单列，不计入分母，避免详细回答被误判。",
        "- **延迟**：单任务墙钟时间，报告均值、P50、P95；包含模型调用和检索，不包含人工盲票。",
        "- **成本**：按 DeepSeek `deepseek-flash` 空闲时段公开价估算（输入缓存未命中 $0.15/M、命中 $0.003/M、输出 $0.60/M），记录实际 token 用量。",
        "- **工具调用**：`search_web` 调用次数，含参数无效和检索无结果。",
        "- **人工偏好**：隐藏架构标签的左右盲票；多 Agent 胜率 = 多 Agent 胜场 / 有效决胜场，平局不计入分母。",
        "",
        "## 逐任务结果",
        "",
        "| 任务 | 单 Agent 成功 | 单 Agent 引用 | 多 Agent 成功 | 多 Agent 引用 | 多/单 延迟 | 多/单 成本 |",
        "| --- | --- | ---: | --- | ---: | ---: | ---: |",
    ]
    rows = {(row["task_id"], row["arm"]): row for row in report.get("per_task", [])}
    task_ids = sorted({task_id for task_id, _ in rows})
    for task_id in task_ids:
        s = rows.get((task_id, "single"))
        m = rows.get((task_id, "multi"))
        if not s or not m:
            continue
        latency_ratio = m["latency_s"] / s["latency_s"] if s["latency_s"] else 0
        cost_ratio = m["cost_usd"] / s["cost_usd"] if s["cost_usd"] else 0
        lines.append(
            f"| {task_id} | {'✅' if s['evaluation']['success'] else '❌'} | "
            f"{s['evaluation']['citation_accuracy']:.0%} | {'✅' if m['evaluation']['success'] else '❌'} | "
            f"{m['evaluation']['citation_accuracy']:.0%} | {latency_ratio:.2f}× | {cost_ratio:.2f}× |"
        )
    lines += [
        "",
        "## 人工盲票",
        "",
        f"- 状态：{human.get('status', 'pending')}",
        f"- 已投票数：{human.get('decisive_votes', 0)}，多 Agent 胜：{human.get('multi_wins', 0)}，"
        f"单 Agent 胜：{human.get('single_wins', 0)}，平局：{human.get('ties', 0)}",
        f"- 多 Agent 胜率：{human.get('multi_win_rate'):.1%}" if human.get("multi_win_rate") is not None else "- 多 Agent 胜率：—",
        "",
        "盲票文件：`evals/ballot.html`（打开后投票并导出 CSV）或 `evals/ballot.csv`。导出后运行：",
        "",
        "```bash",
        "python -m agent_ab_test --tally evals/ballot_votes.csv",
        "```",
        "",
        "## 公平性说明",
        "",
        "- 两条链路使用同一模型、同一温度、同一任务、同一份缓存证据池和同一排序检索器。",
        "- 单 Agent 最多检索 4 次；多 Agent 的 Planner 拆 2~3 个子问题，每个 Researcher 最多检索 1 次，总检索次数不超过 4 次。",
        "- 多 Agent 的 Writer 可以拿到全部证据和 Researcher notes；Verifier 只检查引用支持，不替 Writer 生成内容。",
        "- 失败任务计入成功率和延迟分母；单任务异常不会中断整批实验。",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
