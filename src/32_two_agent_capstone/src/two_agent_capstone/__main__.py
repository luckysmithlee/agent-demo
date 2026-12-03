"""启动审批界面，或运行 20 道任务的配对评测。"""

import argparse
import json
from pathlib import Path
from tempfile import mkdtemp

from .evaluation import evaluate
from .web import serve


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    ui = commands.add_parser("serve", help="启动本地审批界面")
    ui.add_argument("--port", type=int, default=8766)
    ui.add_argument("--workspace", type=Path, help="已有的产物目录，默认新建临时工作区")
    benchmark = commands.add_parser("benchmark", help="对同一批任务运行单、双 Agent")
    benchmark.add_argument("--details", action="store_true", help="在 JSON 中附带逐任务方案与计量")
    benchmark.add_argument(
        "--live", type=float, nargs=3, metavar=("INPUT", "OUTPUT", "CACHE_HIT"),
        help="使用真实模型，传入每百万输入、输出、缓存命中 token 的美元单价",
    )
    args = parser.parse_args()
    try:
        if args.command == "serve":
            serve(args.workspace or Path(mkdtemp(prefix="two-agent-capstone-")), args.port)
            return 0
        backend = None
        if args.live is not None:
            from .live import LiveBackend

            backend = LiveBackend(*args.live)
        report = evaluate(backend)
        all_failed = all(row["error"] is not None for row in report["rows"])
        if not args.details:
            if all_failed:
                report["error"] = report["rows"][0]["error"]
            del report["rows"]
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return int(all_failed)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
