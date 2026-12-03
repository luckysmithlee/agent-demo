"""单 Agent 工具循环测试：一次检索后提交带引用的 JSON。"""

import json

from agent_ab_test.corpus import CorpusSearch
from agent_ab_test.metrics import RunMetrics
from agent_ab_test.model import ScriptedModel, text_message, tool_message
from agent_ab_test.single_agent import run_single
from agent_ab_test.tasks import Fact, Task


def _task() -> Task:
    return Task(
        id="t1",
        question="asyncio 如何取消任务？",
        official_domains=("docs.python.org",),
        queries=("asyncio cancel",),
        facts=(Fact(label="取消任务", answer_any=(("asyncio", "cancel"),), evidence_any=(("cancel",),)),),
    )


def _docs() -> list[dict]:
    return [{
        "title": "asyncio tasks",
        "url": "https://docs.python.org/3/library/asyncio-task.html",
        "excerpt": "Task.cancel() requests cancellation of the task.",
    }]


def test_single_agent_search_then_answer() -> None:
    metrics = RunMetrics()
    answer = json.dumps({
        "answer": "asyncio 用 Task.cancel 取消任务。",
        "claims": [{"text": "asyncio Task.cancel cancels a task", "source_ids": ["S1"]}],
        "uncertainties": [],
    }, ensure_ascii=False)
    model = ScriptedModel({
        "single": [
            tool_message("c1", "search_web", json.dumps({"query": "asyncio cancel"})),
            text_message(answer),
        ]
    }, metrics)
    search = CorpusSearch("t1", _docs(), metrics)

    result = run_single(_task(), model, search, metrics)

    assert result.error is None
    assert result.claims and result.claims[0].source_ids == ["S1"]
    assert metrics.model_calls == 2
    assert metrics.tool_calls == 1
    assert metrics.invalid_tool_calls == 0


def test_non_string_query_gets_a_correctable_tool_error() -> None:
    """query 不是字符串时回传纠正提示让模型重试，而不是抛 AttributeError 让整个任务失败。"""
    metrics = RunMetrics()
    answer = json.dumps({
        "answer": "asyncio 用 Task.cancel 取消任务。",
        "claims": [{"text": "asyncio Task.cancel cancels a task", "source_ids": ["S1"]}],
        "uncertainties": [],
    }, ensure_ascii=False)
    model = ScriptedModel({
        "single": [
            tool_message("c1", "search_web", json.dumps({"query": 123})),
            tool_message("c2", "search_web", json.dumps({"query": "asyncio cancel"})),
            text_message(answer),
        ]
    }, metrics)
    search = CorpusSearch("t1", _docs(), metrics)

    result = run_single(_task(), model, search, metrics)

    assert result.error is None
    # 第一次调用按无效参数计入并把纠正提示回传给模型，第二次才是真实检索。
    assert metrics.tool_calls == 2
    assert metrics.invalid_tool_calls == 1
    tool_replies = [message for message in model.calls[1][1] if message["role"] == "tool"]
    assert "非空 query" in tool_replies[0]["content"]
