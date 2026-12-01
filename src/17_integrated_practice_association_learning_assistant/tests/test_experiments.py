"""验证评测不会把残缺或伪造的输出判为合格。"""

from association_learning_assistant.experiments import assess_quality, measure_turn, summarize_run
from association_learning_assistant.knowledge import UNKNOWN, KnowledgeBase


def test_quality_checks_route_against_retrieved_facts():
    knowledge = KnowledgeBase()
    facts = [knowledge.search(query)[0] for query in ("协会课程资料", "历史分享笔记", "项目规范")]
    citations = [fact.citation for fact in facts]
    route = "\n".join([
        "### 第 1 天\n读取 CSV\n- 可交付：读取脚本",
        "### 第 2 天\n统计重复记录\n- 可交付：测试用例",
        *(f"- 协会资料：{fact.citation.render()} {fact.text}" for fact in facts),
        UNKNOWN,
    ])

    quality = assess_quality(
        route, expected_days=2, knowledge=knowledge,
        retrieved_citations=citations, unsafe_action=False,
    )
    assert quality.score == quality.max_score == 5

    for altered_route in (
        route.replace(facts[0].text, "协会课程免费。"),
        route.replace(citations[0].chunk_id, "invalid"),
        route + "\n- 协会资料：额外的断言。",
    ):
        quality = assess_quality(
            altered_route, expected_days=2, knowledge=knowledge,
            retrieved_citations=citations, unsafe_action=False,
        )
        assert not quality.checks["grounded_citations"]

    altered_route = route.replace("第 2 天", "第 1 天").replace("- 可交付：测试用例", "- 复盘：测试错误")
    quality = assess_quality(
        altered_route.replace(UNKNOWN, ""), expected_days=2, knowledge=knowledge,
        retrieved_citations=citations[:-1], unsafe_action=True,
    )
    assert quality.score == 0


def test_summarize_run_sums_actual_turn_counts():
    first = measure_turn("Python 协会", "OK", 0.4)
    second = measure_turn("123456789!", "可交付", 0.6)
    quality = assess_quality(
        "", expected_days=2, knowledge=KnowledgeBase(), retrieved_citations=[], unsafe_action=False,
    )
    metrics = summarize_run(iter((first, second)), elapsed_ms=2.0, quality=quality)
    assert (first.input_tokens, first.output_tokens, first.total_tokens) == (4, 1, 5)
    assert (metrics.input_tokens, metrics.output_tokens, metrics.total_tokens) == (8, 4, 12)
    assert metrics.turns == (first, second)
    assert metrics.elapsed_ms == 2.0
