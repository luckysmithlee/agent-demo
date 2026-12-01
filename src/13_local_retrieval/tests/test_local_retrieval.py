from evals.run_eval import CASE, evaluate
from local_retrieval import search


def test_short_chinese_query_ranks_the_budget_document_first():
    hits = search("预算审批", k=2)

    assert len(hits) == 2
    assert hits[0]["doc_id"] == "club_rule_2026"
    assert hits[0]["score"] > hits[1]["score"] == 0
    assert search("预算审批", k=0) == []


def test_generation_checks_the_answer_in_retrieved_evidence():
    hits = search(CASE["question"])

    assert evaluate(CASE, hits, hits[0]["text"]) == {
        "retrieval_hit": True,
        "generation_pass": True,
    }
    assert evaluate(CASE, hits, "不需要二次审批。") == {
        "retrieval_hit": True,
        "generation_pass": False,
    }


def test_zero_score_document_does_not_count_as_retrieved_evidence():
    hits = search("场地容量")
    assert hits[1]["doc_id"] == "club_rule_2026"
    assert hits[1]["score"] == 0
    assert evaluate(CASE, hits, hits[1]["text"]) == {
        "retrieval_hit": False,
        "generation_pass": None,
    }
