"""运行本地笔记学习卡片示例。"""

import argparse
import json
import logging
from dataclasses import asdict
from pathlib import Path

from . import NoteTools, run_agent
from .provider import build_completer


def main() -> int:
    """读取用户请求与目录，输出 JSON 状态并以退出码表示完成情况。"""
    parser = argparse.ArgumentParser(description="整理本地技术笔记并保存学习卡片")
    parser.add_argument("request", help="要整理的技术主题和任务")
    parser.add_argument("--notes", type=Path, default=Path("notes"), help="只读笔记目录")
    parser.add_argument("--workspace", type=Path, default=Path("workspace"), help="报告保存目录")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        result = run_agent(args.request, build_completer(), NoteTools(args.notes, args.workspace))
    except (OSError, ValueError, RuntimeError) as exc:
        print(json.dumps({"status": "error", "answer": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
    return 0 if result.status == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
