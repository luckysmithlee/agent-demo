"""用配置的真实模型修复 project/ 中的缺陷并验收。模型配置读取仓库根目录的 .env。"""

import argparse
import json
import tempfile
from pathlib import Path

from .runner import run_and_verify
from .runtime import MAX_MODEL_TURNS


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="尚不存在的运行产物目录，默认在临时目录下创建")
    parser.add_argument("--max-turns", type=int, default=MAX_MODEL_TURNS, help="模型轮次上限，默认 24")
    args = parser.parse_args()
    from .provider import build_model

    try:
        model = build_model()
    except (ImportError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")
    output_dir = args.output or Path(tempfile.mkdtemp(prefix="coding-agent-")) / "run"
    try:
        report = run_and_verify(output_dir, model, max_turns=args.max_turns)
    except (FileExistsError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
