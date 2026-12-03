"""多 Agent 流程测试：Planner → Researcher → Writer → Verifier 的交接与计量。"""

import json

from agent_ab_test.corpus import CorpusSearch
from agent_ab_test.metrics import RunMetrics
from agent_ab_test.model import ScriptedModel, text_message, tool_message
from agent_ab_test.multi_agent import run_multi
from agent_ab_test.tasks import Fact, Task


def _task() -> Task:
    return Task(
        id="t1",
        question="asyncio 如何取消任务？",
        official_domains=("docs.python.org",),
        queries=("asyncio cancel", "asyncio TaskGroup"),
        facts=(Fact(label="取消任务", answer_any=(("asyncio", "cancel"),), evidence_any=(("cancel",),)),),
    )


def _docs() -> list[dict]:
    return [{
        "title": "asyncio tasks",
        "url": "https://docs.python.org/3/library/asyncio-task.html",
        "excerpt": "Task.cancel() requests cancellation of the task.",
    }]


def test_multi_agent_handoffs() -> None:
    metrics = RunMetrics()
    plan = json.dumps({"subquestions": ["asyncio cancel", "asyncio TaskGroup"]})
    note = json.dumps({"note": "asyncio Task.cancel cancels a task", "source_ids": ["S1"]})
    answer = json.dumps({
        "answer": "asyncio 用 Task.cancel 取消任务。",
        "claims": [{"text": "asyncio Task.cancel cancels a task", "source_ids": ["S1"]}],
        "uncertainties": [],
    }, ensure_ascii=False)
    model = ScriptedModel({
        "planner": [text_message(plan)],
        "researcher": [
            tool_message("c1", "search_web", json.dumps({"query": "asyncio cancel"})),
            text_message(note),
        ],
        "writer": [text_message(answer)],
        "reviser": [text_message(answer)],
        "verifier": [text_message(json.dumps({"unsupported": [], "missing_facts": []}))],
    }, metrics)
    search = CorpusSearch("t1", _docs(), metrics)

    result, trace = run_multi(_task(), model, search, metrics)

    assert result.error is None
    assert result.claims and result.claims[0].source_ids == ["S1"]
    assert len(trace.subquestions) == 2
    assert any(note["note"] for note in trace.notes)
    assert trace.verifier == {"unsupported": [], "missing_facts": []}
    assert trace.revised is False
    # 1 planner + 3 researcher（第一子问题检索+note，第二子问题直接 note）+ 1 writer + 1 verifier
    assert metrics.model_calls == 6
    assert metrics.tool_calls == 1


def test_researcher_rejects_second_search() -> None:
    metrics = RunMetrics()
    plan = json.dumps({"subquestions": ["asyncio cancel", "asyncio TaskGroup"]})
    model = ScriptedModel({
        "planner": [text_message(plan)],
        "researcher": [
            tool_message("c1", "search_web", json.dumps({"query": "asyncio cancel"})),
            tool_message("c2", "search_web", json.dumps({"query": "asyncio cancel"})),
            text_message(json.dumps({"note": "asyncio Task.cancel cancels a task", "source_ids": ["S1"]})),
        ],
        "writer": [text_message(json.dumps({
            "answer": "asyncio 用 Task.cancel 取消任务。",
            "claims": [{"text": "asyncio Task.cancel cancels a task", "source_ids": ["S1"]}],
        }))],
        "reviser": [text_message(json.dumps({
            "answer": "asyncio 用 Task.cancel 取消任务。",
            "claims": [{"text": "asyncio Task.cancel cancels a task", "source_ids": ["S1"]}],
        }))],
        "verifier": [text_message(json.dumps({"unsupported": [], "missing_facts": []}))],
    }, metrics)
    search = CorpusSearch("t1", _docs(), metrics)

    result, trace = run_multi(_task(), model, search, metrics)

    assert result.error is None
    # 同一个 researcher 第二次请求检索被拒绝：只发生一次真实检索，另一次计入 invalid。
    assert metrics.tool_calls == 2
    assert metrics.invalid_tool_calls == 1


def test_researcher_recovers_from_non_string_query() -> None:
    """query 不是字符串时按无效参数纠正并允许重新检索，而不是抛 AttributeError 让整个任务失败。"""
    metrics = RunMetrics()
    plan = json.dumps({"subquestions": ["asyncio cancel", "asyncio TaskGroup"]})
    model = ScriptedModel({
        "planner": [text_message(plan)],
        "researcher": [
            tool_message("c1", "search_web", json.dumps({"query": None})),
            tool_message("c2", "search_web", json.dumps({"query": "asyncio cancel"})),
            text_message(json.dumps({"note": "asyncio Task.cancel cancels a task", "source_ids": ["S1"]})),
        ],
        "writer": [text_message(json.dumps({
            "answer": "asyncio 用 Task.cancel 取消任务。",
            "claims": [{"text": "asyncio Task.cancel cancels a task", "source_ids": ["S1"]}],
        }))],
        "reviser": [text_message(json.dumps({
            "answer": "asyncio 用 Task.cancel 取消任务。",
            "claims": [{"text": "asyncio Task.cancel cancels a task", "source_ids": ["S1"]}],
        }))],
        "verifier": [text_message(json.dumps({"unsupported": [], "missing_facts": []}))],
    }, metrics)
    search = CorpusSearch("t1", _docs(), metrics)

    result, trace = run_multi(_task(), model, search, metrics)

    assert result.error is None
    # 第一个 researcher：无效参数一次、真实检索一次；第二个 researcher 直接提交 note。
    assert metrics.tool_calls == 2
    assert metrics.invalid_tool_calls == 1
