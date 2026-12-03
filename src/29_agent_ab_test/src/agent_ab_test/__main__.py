"""命令行入口：运行实验、生成盲票、汇总人工投票并判定。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .ballot import BALLOT_KEY, generate, tally
from .experiment import run_experiment
from .report import write_markdown
from .tasks import load_tasks
from .verdict import decide

LAB_ROOT = Path(__file__).resolve().parents[2]
EVALS = LAB_ROOT / "evals"


def _load_results(path: Path) -> dict:
    if not path.exists():
        raise SystemExit(f"找不到结果文件：{path}，请先运行实验")
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="单 Agent vs 多 Agent AB Test")
    parser.add_argument("--mode", choices=["live", "scripted"], default="live", help="live 调真实模型，scripted 用固定脚本")
    parser.add_argument("--limit", type=int, default=None, help="只跑前 N 个任务")
    parser.add_argument("--workers", type=int, default=4, help="并发任务数")
    parser.add_argument("--arms", default="single,multi", help="逗号分隔的架构列表")
    parser.add_argument("--out", type=Path, default=None, help="逐任务结果文件；默认按模式区分")
    parser.add_argument("--report", type=Path, default=None, help="汇总报告文件；默认按模式区分")
    parser.add_argument("--report-md", type=Path, default=None, help="Markdown 报告；默认按模式区分")
    parser.add_argument("--ballot-dir", type=Path, default=EVALS, help="盲票输出目录")
    parser.add_argument("--tally", type=Path, default=None, help="人工投票 CSV；提供时只汇总，不重跑实验")
    args = parser.parse_args()

    # live 沿用已有结果文件；scripted 使用独立文件，避免误把真实结果当成脚本结果续跑。
    suffix = "" if args.mode == "live" else "_scripted"
    args.out = args.out or EVALS / f"results{suffix}.json"
    args.report = args.report or EVALS / f"report{suffix}.json"
    args.report_md = args.report_md or EVALS / f"report{suffix}.md"

    if args.tally:
        results = _load_results(args.out)
        from .experiment import _report

        report = _report(load_tasks(), results["rows"], results.get("mode", "live"))
        human = {"status": "done", **tally(args.tally, args.ballot_dir / BALLOT_KEY)}
    else:
        tasks = load_tasks()
        if args.limit:
            tasks = tasks[: args.limit]
        report = run_experiment(
            tasks,
            arms=tuple(arm.strip() for arm in args.arms.split(",") if arm.strip()),
            mode=args.mode,
            workers=args.workers,
            out=args.out,
        )
        human = {"status": "pending", "decisive_votes": 0, "multi_wins": 0, "single_wins": 0, "ties": 0, "multi_win_rate": None}

    report["human_preference"] = human
    report["verdict"] = decide(report, human)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(report, args.report_md)
    # 计票时直接改 ballot.csv 并汇总；此处再生成盲票会清空刚读入的投票和备注。
    if report.get("per_task") and not args.tally:
        ballot = generate(report, args.ballot_dir)
        report["ballot"] = ballot
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    single = report.get("metrics", {}).get("single", {})
    multi = report.get("metrics", {}).get("multi", {})
    print(json.dumps({
        "verdict": report["verdict"]["verdict"],
        "reasons": report["verdict"]["reasons"],
        "single": single,
        "multi": multi,
        "human": human,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
