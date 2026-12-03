"""从命令行运行离线演示或实时调研，分别输出交接 JSON 和文章。"""

import argparse
import json

from . import SearchHit, run

SAMPLE_TOPIC = "协会 Git 入门工作坊"
SAMPLE_HITS = [
    SearchHit("活动公告", "https://club.example/git/announcement", "Git 入门工作坊在周六 14:00 至 16:00 举行。"),
    SearchHit("参与说明", "https://club.example/git/requirements", "首次使用 Git 的成员需自带能运行 Git 的电脑。"),
]


def _demo_research(messages: list[dict]) -> dict:
    """从固定示例片段构造研究结果，模拟整理模型。"""
    evidence = json.loads(messages[-1]["content"])["evidence"]
    return {"content": json.dumps({
        "facts": [{"text": row["excerpt"], "source_ids": [row["id"]]} for row in evidence],
        "uncertainties": ["现有资料未说明是否支持远程参加。"],
    }, ensure_ascii=False)}


def _demo_writer(messages: list[dict]) -> dict:
    """从交接 JSON 组装示例文章。"""
    report = json.loads(messages[-1]["content"])
    return {"content": json.dumps({
        "title": "活动参与指南",
        "paragraphs": [{
            "text": "".join(fact["text"] for fact in report["facts"]),
            "fact_ids": [fact["id"] for fact in report["facts"]],
        }],
        "uncertainties": report["uncertainties"],
    }, ensure_ascii=False)}


def main() -> None:
    """离线支持固定主题；实时模式由 Lab 05 提供模型和检索。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("topic", nargs="?", default=SAMPLE_TOPIC, help="研究主题")
    parser.add_argument("--live", action="store_true", help="使用实时搜索和模型")
    args = parser.parse_args()
    if not args.live and args.topic.strip() != SAMPLE_TOPIC:
        parser.error(f"离线演示只覆盖「{SAMPLE_TOPIC}」，其他主题请使用 --live")

    try:
        if args.live:
            from technical_research.providers import build_completer, search_web

            complete = build_completer(enable_search=False)
            report, article = run(
                args.topic, search=search_web, research_complete=complete, writer_complete=complete,
            )
        else:
            report, article = run(
                args.topic, search=lambda _topic: SAMPLE_HITS,
                research_complete=_demo_research, writer_complete=_demo_writer,
            )
    except (RuntimeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps({"research": report.model_dump(), "article": article.model_dump()}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
