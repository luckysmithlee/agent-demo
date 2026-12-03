"""评分口径测试：成功、引用准确率、精确率和伪造引用。"""

from types import SimpleNamespace

from agent_ab_test.corpus import Evidence
from agent_ab_test.evaluate import evaluate_result
from agent_ab_test.single_agent import AgentResult, Claim
from agent_ab_test.tasks import Fact, Task


def _task() -> Task:
    return Task(
        id="t1",
        question="asyncio 如何取消任务？",
        official_domains=("docs.python.org",),
        queries=("asyncio cancel",),
        facts=(Fact(label="取消任务", answer_any=(("asyncio", "cancel"),), evidence_any=(("cancel",),)),),
    )


def _search() -> SimpleNamespace:
    return SimpleNamespace(evidence=[
        Evidence("S1", "asyncio tasks", "https://docs.python.org/3/library/asyncio-task.html",
                 "Task.cancel() requests cancellation of the task.")
    ])


def test_success_and_citation_metrics() -> None:
    result = AgentResult("answer", [Claim(text="asyncio Task.cancel cancels a task", source_ids=["S1"])], [])
    evaluation = evaluate_result(_task(), result, _search())
    assert evaluation["success"] is True
    assert evaluation["citation_accuracy"] == 1.0
    assert evaluation["citation_precision"] == 1.0
    assert evaluation["official_source"] is True


def test_extra_claims_do_not_lower_precision() -> None:
    result = AgentResult("answer", [
        Claim(text="asyncio Task.cancel cancels a task", source_ids=["S1"]),
        Claim(text="additional detail", source_ids=["S1"]),
    ], [])
    evaluation = evaluate_result(_task(), result, _search())
    assert evaluation["citation_precision"] == 1.0
    assert evaluation["extra_claims"] == 1
    assert evaluation["required_claims"] == 1


def test_fabricated_citation_fails() -> None:
    result = AgentResult("answer", [Claim(text="asyncio Task.cancel cancels a task", source_ids=["S9"])], [])
    evaluation = evaluate_result(_task(), result, _search())
    assert evaluation["success"] is False
    assert evaluation["fabricated_citations"] == 1
    assert evaluation["unresolved_source_ids"] == ["S9"]


def test_missing_fact_fails() -> None:
    result = AgentResult("answer", [Claim(text="unrelated claim", source_ids=["S1"])], [])
    evaluation = evaluate_result(_task(), result, _search())
    assert evaluation["success"] is False
    assert evaluation["citation_accuracy"] == 0.0
    assert evaluation["facts"][0]["covered"] is False
