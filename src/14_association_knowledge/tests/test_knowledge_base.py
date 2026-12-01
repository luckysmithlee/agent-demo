"""验证语料覆盖、引用回溯和权限过滤的边界。"""

import json
from pathlib import Path

import pytest

from association_knowledge import METHODS, UNKNOWN, KnowledgeBase


def test_bundled_corpus():
    data = Path(__file__).resolve().parents[1] / "src/association_knowledge/data"
    rows = [json.loads(line) for source in data.glob("*.jsonl") for line in source.read_text(encoding="utf-8").splitlines()]
    assert len({row["id"] for row in rows}) == len(rows) >= 50
    assert {row["category"] for row in rows} == {
        "charter", "activity_policy", "retrospective", "tech_talk", "project_standard",
    }

    knowledge = KnowledgeBase()
    answer = knowledge.answer("协会的会费年度从哪一天开始？")
    citation, = answer.citations
    source = json.loads((data / citation.source).read_text(encoding="utf-8").splitlines()[citation.line - 1])
    section, = (item for item in source["sections"] if item["locator"] == citation.locator)
    assert citation.document_id == source["id"]
    assert answer.text == f'{section["text"]} [1]'


@pytest.mark.parametrize("method", METHODS)
def test_hidden_section_cannot_change_visible_rank_or_answer(tmp_path, method):
    question = "报告归档保留多久？"
    public = {
        "id": "public",
        "title": "报告归档规范",
        "category": "project_standard",
        "date": "2026-01-01",
        "owner": "项目组",
        "audience": ["public"],
        "sections": [{"locator": "保留期限", "text": "报告归档保留 30 天。", "questions": [question]}],
    }
    public_file = tmp_path / "public.jsonl"
    public_file.write_text(json.dumps(public), encoding="utf-8")
    baseline = KnowledgeBase(tmp_path)

    restricted = {
        **public,
        "id": "restricted",
        "audience": ["board"],
        "sections": [{"locator": "保留期限", "text": "报告归档保留 7 年。", "questions": [question]}],
    }
    restricted_file = tmp_path / "restricted.jsonl"
    restricted_file.write_text(json.dumps(restricted), encoding="utf-8")
    knowledge = KnowledgeBase(tmp_path)

    # 无权限的文本即使与公开问题完全重合，也不能进入语料统计或回答。
    assert knowledge.search(question, method=method) == baseline.search(question, method=method)
    assert knowledge.answer(question, method=method) == baseline.answer(question, method=method)
    assert knowledge.answer(question, method=method).text == "报告归档保留 30 天。 [1]"

    conflict = knowledge.answer(question, user_id="board", method=method)
    assert conflict.text.startswith("不知道。")
    assert {citation.document_id for citation in conflict.citations} == {"public", "restricted"}

    unsupported = "报告归档需要谁批准？"
    assert knowledge.search(unsupported, method=method)
    answer = knowledge.answer(unsupported, method=method)
    assert (answer.text, answer.citations) == (UNKNOWN, ())

    restricted["audience"] = ["未知访问组"]
    restricted_file.write_text(json.dumps(restricted), encoding="utf-8")
    with pytest.raises(ValueError, match=r"restricted\.jsonl:1 audience"):
        KnowledgeBase(tmp_path)


def test_duplicate_audience_cannot_override_access(tmp_path):
    source = tmp_path / "ambiguous.jsonl"
    source.write_text('{"audience": ["board"], "audience": ["public"]}', encoding="utf-8")
    with pytest.raises(ValueError, match=r"ambiguous\.jsonl:1 JSON 对象键重复：audience"):
        KnowledgeBase(tmp_path)
