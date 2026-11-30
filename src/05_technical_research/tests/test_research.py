import json
import runpy
from dataclasses import replace
from pathlib import Path

import pytest

from technical_research import SearchHit, research_topic


TOPIC = "Python 生成器和迭代器"
QUERY = "Python generators and iterators official docs"


@pytest.fixture
def hits():
    return [
        SearchHit("Python 教程", "https://docs.python.org/3/tutorial/classes.html", "生成器按需执行。"),
        SearchHit("语言参考", "https://docs.python.org/3/reference/expressions.html", "yield 暂停执行。"),
        SearchHit("PEP 255", "https://peps.python.org/pep-0255/", "生成器保存执行状态。"),
        SearchHit("PEP 342", "https://peps.python.org/pep-0342/", "send 可以向生成器传值。"),
        SearchHit("数据模型", "https://docs.python.org/3/reference/datamodel.html", "迭代协议用 __next__ 取值。"),
    ]


def tool_call(call_id, query, *, name="search_web", arguments=None):
    return {
        "id": str(call_id),
        "type": "function",
        "function": {
            "name": name,
            "arguments": json.dumps({"query": query}) if arguments is None else arguments,
        },
    }


def answer(source_ids=(1, 2, 3, 4, 5)):
    return {
        "role": "assistant",
        "content": json.dumps({
            "sources": [{"id": source_id, "finding": "文档说明了生成器的行为。"} for source_id in source_ids],
            "conclusion": "生成器支持按需迭代，并能在挂起时保留执行状态 [1] [2] [3] [4] [5]。",
        }),
    }


@pytest.fixture
def successful_result(hits):
    replies = iter([{"role": "assistant", "tool_calls": [tool_call(1, QUERY)]}, answer()])
    return research_topic(TOPIC, search=lambda _: hits, complete=lambda _: next(replies))


def test_five_sources_are_taken_from_search_evidence(hits, successful_result):
    assert successful_result.error is None
    assert successful_result.topic == TOPIC
    assert [(source.title, source.url) for source in successful_result.sources] == [
        (hit.title, hit.url) for hit in hits
    ]
    assert "[1]" in successful_result.conclusion
    assert successful_result.steps == 2
    assert successful_result.invalid_tool_calls == 0


def test_document_aliases_do_not_count_as_new_sources(hits):
    hits[0] = replace(hits[0], title="Python 官方教程的类、生成器和迭代器")
    hits[1] = replace(hits[1], title="Python language reference for generator expressions")
    variants = [
        SearchHit("翻译版", "https://docs.python.org/zh-cn/3.12/tutorial/classes.html?highlight=class", "译文证据"),
        SearchHit(hits[1].title, "https://mirror.example.org/expressions.html", "镜像证据"),
        SearchHit("追踪链接", hits[0].url + "?utm_source=newsletter#scopes", "相同页面"),
    ]
    replies = iter([{"tool_calls": [tool_call(1, QUERY)]}, answer()])
    result = research_topic(
        TOPIC, search=lambda _: [*hits[:2], *variants, *hits[2:]], complete=lambda _: next(replies),
    )

    assert [source.url for source in result.sources] == [hit.url for hit in hits]


def test_source_keys_identify_versions_and_keep_independent_generic_titles():
    from technical_research.agent import source_keys

    assert source_keys("第 18 版", "https://www.postgresql.org/docs/18/sql-vacuum.html") & source_keys(
        "当前版本", "https://www.postgresql.org/docs/current/sql-vacuum.html",
    )
    assert source_keys("规范源码", "https://github.com/open-telemetry/opentelemetry-specification/blob/main/specification/context/api-propagators.md") & source_keys(
        "发布页", "https://opentelemetry.io/docs/specs/otel/context/api-propagators/",
    )
    assert not source_keys("Introduction", "https://example.org/intro") & source_keys(
        "Introduction", "https://example.com/intro",
    )


def test_invalid_tool_calls_are_counted_individually(hits):
    calls = [
        tool_call(1, QUERY),
        tool_call(2, "wrong tool", name="unknown_tool"),
        tool_call(3, "invalid JSON", arguments="{"),
        tool_call(4, f"  {QUERY}  "),
        tool_call(5, "provider failure"),
        tool_call(6, "no results"),
        tool_call(7, "no new results"),
        tool_call(8, "extra arguments", arguments='{"query":"python","extra":true}'),
        {"type": "function", "function": {"name": "search_web", "arguments": "{}"}},
    ]
    replies = iter([{"role": "assistant", "tool_calls": calls}, answer()])
    searches = []

    def search(query):
        searches.append(query)
        if query == "provider failure":
            raise RuntimeError("搜索服务失败")
        return [] if query == "no results" else hits

    result = research_topic(TOPIC, search=search, complete=lambda _: next(replies))

    assert result.error is None
    assert result.steps == 2
    assert result.invalid_tool_calls == 8
    assert searches == [QUERY, "provider failure", "no results", "no new results"]


@pytest.mark.parametrize("source_ids", [(1, 2, 3, 4, 99), (1, 2, 3, 4, 4)])
def test_rejects_unsupported_and_repeated_citations_at_step_limit(hits, source_ids):
    replies = iter([
        {"role": "assistant", "tool_calls": [tool_call(1, QUERY)]},
        *[answer(source_ids)] * 5,
    ])

    result = research_topic(TOPIC, search=lambda _: hits, complete=lambda _: next(replies))

    assert result.error
    assert result.steps == 6
    assert result.invalid_tool_calls == 0


def test_last_step_cannot_execute_a_search():
    calls = [tool_call(index, f"query {index}") for index in range(1, 7)]
    replies = iter({"tool_calls": [call]} for call in calls)
    queries = []

    def search(query):
        queries.append(query)
        return [SearchHit(query, f"https://docs.python.org/{len(queries)}", "证据内容")]

    result = research_topic(TOPIC, search=search, complete=lambda _: next(replies))

    assert len(queries) == 5
    assert result.steps == 6
    assert result.invalid_tool_calls == 1
    assert "报告轮仍请求检索" in result.error


def test_eval_includes_failed_topics_in_metrics(tmp_path, monkeypatch, successful_result):
    eval_path = Path(__file__).resolve().parents[1] / "evals" / "run_eval.py"
    run_eval = runpy.run_path(str(eval_path))["run_eval"]
    sources = successful_result.sources
    duplicate_source = replace(sources[0], url=f"{sources[0].url}#another-section")
    failed_result = replace(
        successful_result, sources=(*sources[:4], duplicate_source), steps=4, invalid_tool_calls=3,
    )
    results = iter([successful_result, failed_result])
    monkeypatch.setitem(run_eval.__globals__, "research_topic", lambda _: next(results))
    cases_path = tmp_path / "topics.jsonl"
    cases_path.write_text("\n".join(
        json.dumps({"id": case_id, "topic": TOPIC, "official_domains": ["python.org"]})
        for case_id in ["ok", "duplicate"]
    ), encoding="utf-8")

    report = run_eval(cases_path)

    assert (report["total"], report["passed"]) == (2, 1)
    assert report["success_rate"] == 0.5
    assert report["average_steps"] == 3
    assert report["invalid_tool_calls"] == 3
    assert report["cases"][1]["failed_checks"] == ["five_distinct_source_documents"]
