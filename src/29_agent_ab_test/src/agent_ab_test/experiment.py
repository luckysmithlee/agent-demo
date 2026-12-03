"""运行 30 个任务 × 两条架构，逐任务落盘，支持断点续跑和并发。"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .corpus import CorpusSearch, load_corpus
from .evaluate import aggregate, evaluate_result
from .metrics import RunMetrics
from .model import Model, ScriptedModel, text_message, tool_message
from .multi_agent import run_multi
from .single_agent import AgentResult, run_single
from .tasks import Task, load_tasks

ModelFactory = Callable[[Task, str, RunMetrics], Model]


def _scripted_model(task: Task, arm: str, metrics: RunMetrics) -> Model:
    """为离线/测试模式生成固定脚本，验证链路而不评价模型能力。"""
    first_fact = task.facts[0]
    claim_text = " ".join(first_fact.answer_any[0])
    answer = json.dumps({
        "answer": f"关于{claim_text}的说明。",
        "claims": [{"text": f"{claim_text}是本题的关键点。", "source_ids": ["S1"]}],
        "uncertainties": [],
    }, ensure_ascii=False)
    note = json.dumps({"note": f"{claim_text}在证据 S1 中有说明。", "source_ids": ["S1"]}, ensure_ascii=False)
    if arm == "single":
        script = {
            "single": [
                tool_message("call_1", "search_web", json.dumps({"query": task.queries[0]})),
                text_message(answer),
            ]
        }
    else:
        plan = json.dumps({"subquestions": list(task.queries[:2])}, ensure_ascii=False)
        script = {
            "planner": [text_message(plan)],
            "researcher": [
                tool_message("call_1", "search_web", json.dumps({"query": task.queries[0]})),
                text_message(note),
            ],
            "writer": [text_message(answer)],
            "reviser": [text_message(answer)],
            "verifier": [text_message(json.dumps({"unsupported": [], "missing_facts": []}))],
        }
    return ScriptedModel(script, metrics)


def _live_model(_task: Task, _arm: str, metrics: RunMetrics) -> Model:
    from .model import LiveModel

    return LiveModel(metrics)


def run_task(
    task: Task, arm: str, model_factory: ModelFactory, corpus: dict[str, list[dict]],
) -> dict:
    """运行一个任务的一条架构，返回可写入报告的完整行。"""
    metrics = RunMetrics()
    search = CorpusSearch(task.id, corpus.get(task.id, []), metrics)
    model = model_factory(task, arm, metrics)
    started = time.perf_counter()
    trace = None
    error = None
    result: AgentResult | None = None
    try:
        if arm == "single":
            result = run_single(task, model, search, metrics)
        elif arm == "multi":
            result, trace = run_multi(task, model, search, metrics)
        else:
            raise ValueError(f"未知架构：{arm}")
    except Exception as exc:  # 单任务失败不拖垮整批实验
        error = f"{type(exc).__name__}: {exc}"
        result = AgentResult(error=error)
    latency = time.perf_counter() - started
    evaluation = evaluate_result(task, result, search)
    return {
        "task_id": task.id,
        "arm": arm,
        "question": task.question,
        "latency_s": round(latency, 3),
        **metrics.snapshot(),
        "result": {
            "answer": result.answer,
            "claims": [claim.model_dump() for claim in result.claims or []],
            "uncertainties": result.uncertainties or [],
            "error": result.error,
            "steps": result.steps,
        },
        "trace": trace.__dict__ if trace else None,
        "evaluation": evaluation,
        "evidence_count": len(search.evidence),
        "evidence": search.snapshot(),
    }


def _resume_rows(
    out: Path, tasks: list[Task], mode: str, arms: tuple[str, ...],
) -> list[dict]:
    """读取可续跑的结果；模式不同直接拒绝，任务或架构不同只保留匹配的行。"""
    try:
        previous = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(previous, dict):
        return []
    config = previous.get("config")
    if not isinstance(config, dict):
        config = {}
    previous_mode = previous.get("mode") or config.get("mode")
    if previous_mode != mode:
        raise ValueError(
            f"结果文件 {out} 属于 {previous_mode!r} 模式，与当前 {mode!r} 模式不一致；"
            "请为两种模式使用不同的 --out 文件。"
        )
    raw_rows = previous.get("rows") or []
    if not isinstance(raw_rows, list):
        raw_rows = []
    current_ids = {task.id for task in tasks}
    allowed_arms = set(arms)
    rows = [
        row for row in raw_rows
        if isinstance(row, dict) and row.get("task_id") in current_ids and row.get("arm") in allowed_arms
    ]
    skipped = len(raw_rows) - len(rows)
    if skipped:
        print(f"[resume] 跳过 {skipped} 行不属于当前任务或架构的结果", flush=True)
    print(f"[resume] 已有 {len(rows)} 行", flush=True)
    return rows


def run_experiment(
    tasks: list[Task],
    *,
    arms: tuple[str, ...] = ("single", "multi"),
    mode: str = "live",
    workers: int = 4,
    corpus: dict[str, list[dict]] | None = None,
    out: Path | None = None,
) -> dict:
    """逐任务运行两条架构，写完一个任务就落盘，便于中断后续跑。

    被中断（如 Ctrl-C）时取消尚未开始的任务：直接退出线程池会等所有排队任务跑完，
    而它们的结果已无人接收，等于白花 API 费用。
    """
    corpus = corpus or load_corpus()
    factory: ModelFactory = _live_model if mode == "live" else _scripted_model
    rows = _resume_rows(out, tasks, mode, arms) if out and out.exists() else []
    done = {(row["task_id"], row["arm"]) for row in rows}
    pending = [(task, arm) for task in tasks for arm in arms if (task.id, arm) not in done]

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(run_task, task, arm, factory, corpus): (task.id, arm) for task, arm in pending}
        try:
            for future in as_completed(futures):
                row = future.result()
                rows.append(row)
                status = "ok" if row["evaluation"]["success"] else "fail"
                print(f"[{row['arm']:6}] {row['task_id']}: {status} {row['latency_s']}s "
                      f"calls={row['model_calls']} tools={row['tool_calls']}", flush=True)
                if out:
                    _write(out, tasks, rows, mode, arms)
        except BaseException:
            for future in futures:
                future.cancel()
            raise

    return _report(tasks, rows, mode)


def _write(out: Path, tasks: list[Task], rows: list[dict], mode: str, arms: tuple[str, ...]) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "mode": mode,
        # 配置随每次落盘更新，续跑时可以据此识别模式混用，也方便人工核对任务集与架构。
        "config": {"mode": mode, "arms": list(arms), "task_ids": [task.id for task in tasks]},
        "rows": rows,
    }
    # 先写临时文件再原子替换：写盘中断不会留下截断的 JSON，续跑时也就不会丢掉已有结果
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(out)


def _report(tasks: list[Task], rows: list[dict], mode: str) -> dict:
    """按架构聚合，并计算多 Agent 相对单 Agent 的差值。"""
    by_arm: dict[str, list[dict]] = {}
    for row in rows:
        by_arm.setdefault(row["arm"], []).append(row)
    metrics = {arm: aggregate(items) for arm, items in by_arm.items()}
    single = metrics.get("single", {})
    multi = metrics.get("multi", {})
    delta = {}
    for key in (
        "success_rate", "citation_accuracy", "citation_precision", "latency_mean", "latency_p95",
        "cost_mean", "tool_calls_mean", "model_calls_mean", "total_tokens",
    ):
        if key in single and key in multi:
            delta[key] = multi[key] - single[key]
    ratios = {"cost_ratio": None, "latency_p95_ratio": None}
    if single.get("cost_mean") and multi.get("cost_mean") is not None:
        ratios["cost_ratio"] = multi["cost_mean"] / single["cost_mean"]
    if single.get("latency_p95") and multi.get("latency_p95") is not None:
        ratios["latency_p95_ratio"] = multi["latency_p95"] / single["latency_p95"]
    return {
        "mode": mode,
        "tasks": len(tasks),
        "rows": len(rows),
        "metrics": metrics,
        "delta_multi_minus_single": delta,
        "ratios": ratios,
        # 报告只保留评分和答案，完整证据留在 results.json，避免报告文件过大。
        "per_task": [
            {key: value for key, value in row.items() if key != "evidence"}
            for row in sorted(rows, key=lambda row: (row["task_id"], row["arm"]))
        ],
    }
