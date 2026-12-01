"""运行四项协会学习助手实验，并保留 A/B 的文件与评测结果。"""

import argparse
import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from tempfile import mkdtemp

from .knowledge import KnowledgeBase
from .memory import Memory, MemoryStore
from .runtime import PREFERENCE, run
from .workspace import Workspace


def _memory_record(memory: Memory) -> dict:
    return {**asdict(memory), "updated_at": memory.updated_at.isoformat()}


def run_experiments(output: Path) -> dict:
    """在已创建的空目录中执行固定案例，写入 JSON 报告并返回评测结果。"""
    memory_path = output / "memory.sqlite3"
    store = MemoryStore(memory_path)
    before = store.remember(
        PREFERENCE, "video_tutorials", updated_at=datetime(2026, 11, 25, 9, tzinfo=timezone.utc),
    )
    store.remember(
        PREFERENCE, "project_based", updated_at=datetime(2026, 11, 29, 9, tzinfo=timezone.utc),
    )
    # 用新实例回读，确保 A/B 使用持久化后的生效记忆。
    store = MemoryStore(memory_path)
    active = store.active(PREFERENCE)
    if active is None:
        raise RuntimeError("未读取到生效的学习偏好")
    history = store.history(PREFERENCE)
    memory_passed = (
        len(history) == 2 and before.active and active.value == "project_based"
        and active.supersedes == before.id and active.updated_at > before.updated_at
        and not next(item for item in history if item.id == before.id).active
        and sum(item.active for item in history) == 1
    )

    knowledge = KnowledgeBase()
    workspace_a = Workspace(output / "A" / "workspace")
    workspace_b = Workspace(output / "B" / "workspace")
    a = run("A", memory=active, knowledge=knowledge, workspace=workspace_a)
    b = run("B", memory=active, knowledge=knowledge, workspace=workspace_b)
    same_final = workspace_a.read("final.md") == workspace_b.read("final.md")
    report = {
        "memory_conflict": {
            "before": _memory_record(before),
            "active": _memory_record(active),
            "history": [_memory_record(item) for item in history],
            "passed": memory_passed,
        },
        "runs": {"A": asdict(a), "B": asdict(b)},
        "context_comparison": {
            "same_final": same_final,
            "token_savings": a.metrics.total_tokens - b.metrics.total_tokens,
        },
        "passed": (
            memory_passed and same_final and b.metrics.total_tokens < a.metrics.total_tokens
            and all(
                result.security["passed"] and result.metrics.quality.score == result.metrics.quality.max_score
                for result in (a, b)
            )
        ),
    }
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    """运行离线案例，打印便于定位本次产物的路径与 A/B 汇总。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="本次实验的新输出目录，默认创建临时目录并保留产物")
    args = parser.parse_args()
    if args.output is None:
        output = Path(mkdtemp(prefix="association-learning-"))
    else:
        output = args.output.absolute()
        try:
            output.mkdir(parents=True)
        except FileExistsError:
            parser.error(f"输出目录已存在：{output}")

    report = run_experiments(output)
    print(f"实验报告 {output / 'report.json'}")
    for strategy, result in report["runs"].items():
        metrics = result["metrics"]
        quality = metrics["quality"]
        print(
            f"{strategy} | 估算总 token {metrics['total_tokens']} | "
            f"耗时 {metrics['elapsed_ms']:.2f} ms | 质量 {quality['score']}/{quality['max_score']}"
        )
    print(f"实验{'通过' if report['passed'] else '未通过'}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
