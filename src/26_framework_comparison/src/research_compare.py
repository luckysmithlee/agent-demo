"""在同一组资料上运行 OpenAI Agents SDK 与 LangGraph。"""

import argparse
import json
import sys
from functools import cache

import agents_version
import graph_version
from agents import AgentsException

from research_shared import SAMPLE_TOPIC, ResearchContext, fixture_search, fixture_writer, live_search, live_writer

RUNNERS = {"a": agents_version.run, "b": graph_version.run}


def main() -> None:
    """将报告写到标准输出，将运行观察和暂停提示写到标准错误。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("framework", choices=("a", "b", "both"), help="A、B 或依次运行两版")
    parser.add_argument("topic", nargs="?", default=SAMPLE_TOPIC, help="待调研的技术主题")
    parser.add_argument("--live", action="store_true", help="使用 Exa 搜索和 DeepSeek 整理")
    parser.add_argument("--trace", action="store_true", help="显示工具、节点和运行状态")
    parser.add_argument("--pause", action="store_true", help="在搜索完成后按 Enter 继续")
    args = parser.parse_args()
    if not (topic := args.topic.strip()):
        parser.error("技术主题不能为空")

    def observe(event: str, **fields: object) -> None:
        if args.trace:
            details = json.dumps(fields, ensure_ascii=False)
            print(f"[{framework.upper()}] {event} {details}", file=sys.stderr)

    def confirm() -> None:
        print(f"[{framework.upper()}] 搜索已完成。按 Enter 继续整理。", file=sys.stderr)
        input()

    try:
        # 同次对照运行只请求一次检索后端，两版仍各自走一遍框架的搜索步骤。
        search = cache(live_search if args.live else fixture_search)
        writer = live_writer() if args.live else fixture_writer
        reports = {}
        for framework in RUNNERS if args.framework == "both" else (args.framework,):
            context = ResearchContext(search, writer, observe, confirm)
            reports[framework] = RUNNERS[framework](topic, context, pause=args.pause).model_dump(mode="json")
    except (AgentsException, ValueError, RuntimeError, EOFError) as exc:
        parser.exit(1, f"调研失败：{exc or '未收到继续确认'}\n")

    output = reports if args.framework == "both" else reports[args.framework]
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
