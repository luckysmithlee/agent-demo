"""使用配置的真实模型研究用户指定的本地资料。"""

import argparse
import json
from pathlib import Path

from .runtime import run_research


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True, help="存放 Markdown 资料的目录")
    parser.add_argument("--output", type=Path, required=True, help="本次运行的新输出目录")
    parser.add_argument("question", help="研究问题")
    args = parser.parse_args()
    from .provider import build_model

    try:
        metrics = run_research(args.question, build_model(), args.corpus, args.output)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    return 0 if metrics["status"] == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
