"""在终端体验协会知识库的检索、引用和角色权限。"""

import argparse
from pathlib import Path

from . import METHODS, Citation, KnowledgeBase


def _source(citation: Citation) -> str:
    return (
        f"{citation.title} / {citation.locator} "
        f"（{citation.document_id}，{citation.date}，{citation.owner}，"
        f"{citation.source}:{citation.line}）"
    )


def main() -> None:
    """使用内置演示用户查询资料，可查看检索候选或带引用的回答。"""
    parser = argparse.ArgumentParser(description="查询协会知识库")
    parser.add_argument("question", help="问题或检索关键词")
    parser.add_argument("--user", default="guest", help="本地演示用户 ID，默认 guest")
    parser.add_argument("--method", choices=METHODS, default="bm25", help="检索方法")
    parser.add_argument("--corpus", type=Path, help="自备 JSONL 语料目录")
    parser.add_argument("--search", action="store_true", help="查看相似度最高的三条可见章节")
    args = parser.parse_args()

    try:
        knowledge = KnowledgeBase(args.corpus)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if args.search:
        hits = knowledge.search(args.question, user_id=args.user, method=args.method)
        for index, hit in enumerate(hits, start=1):
            print(f"[{index}] {_source(hit.citation)}，得分 {hit.score:.4f}\n{hit.text}")
        if not hits:
            print("没有找到相关的可访问资料。")
        return

    answer = knowledge.answer(args.question, user_id=args.user, method=args.method)
    print(answer.text)
    for index, citation in enumerate(answer.citations, start=1):
        print(f"[{index}] {_source(citation)}")


if __name__ == "__main__":
    main()
