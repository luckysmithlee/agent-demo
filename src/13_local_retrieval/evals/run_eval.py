"""用标注问题分别检查 Top K 证据和答案。"""

import json

from local_retrieval import search

CASE = {
    "question": "预算超过 3000 元怎么办？",
    "relevant_doc_ids": ["club_rule_2026"],
    "required_fact": "二次审批",
}


def evaluate(case: dict, hits: list[dict], answer: str) -> dict[str, bool | None]:
    """用标注用例、检索结果和答案评分。未命中标注证据时，生成层返回 None。"""
    evidence = [
        hit["text"]
        for hit in hits
        if hit["score"] > 0 and hit["doc_id"] in case["relevant_doc_ids"]
    ]
    generation_pass = None
    if evidence:
        # shortcut: 仅校验逐字摘录，改用自由生成答案时需检查改写和证据支持关系。
        generation_pass = case["required_fact"] in answer and any(
            answer in text for text in evidence
        )
    return {"retrieval_hit": bool(evidence), "generation_pass": generation_pass}


def main() -> int:
    """运行固定用例并打印分层结果，评测未通过时返回 1。"""
    hits = search(CASE["question"])
    # 用排名第一的正分文档原文作答，便于离线观察答案如何依赖检索证据。
    answer = hits[0]["text"] if hits and hits[0]["score"] > 0 else ""
    result = evaluate(CASE, hits, answer)
    report = {"question": CASE["question"], "hits": hits, "answer": answer, **result}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if result["generation_pass"] is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
