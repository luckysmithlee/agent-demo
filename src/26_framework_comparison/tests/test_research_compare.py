"""通过真实框架运行离线调研，校验结果和暂停边界。"""

import json
import sys
from types import SimpleNamespace

import httpx
import pytest

from research_compare import RUNNERS, main
from research_shared import SAMPLE_HITS, SAMPLE_TOPIC, ResearchContext, fixture_search, fixture_writer


@pytest.mark.parametrize("run", RUNNERS.values(), ids=RUNNERS.keys())
def test_resume_uses_saved_evidence(run):
    events = []

    def confirm():
        assert [event for event in events if event in ("search", "synthesize", "paused")] == ["search", "paused"]

    context = ResearchContext(fixture_search, fixture_writer, lambda event, **_: events.append(event), confirm)
    report = run(SAMPLE_TOPIC, context, pause=True)

    assert [event for event in events if event in ("search", "synthesize", "paused", "resumed")] == [
        "search", "paused", "resumed", "synthesize",
    ]
    assert len(report.conclusions) == 3
    assert [source.url for source in report.sources] == [hit.url for hit in SAMPLE_HITS]
    assert [row.source_ids for row in report.conclusions] == [["S1"], ["S2"], ["S3"]]


def test_cli_both_reuses_evidence(monkeypatch, capsys):
    queries = []

    def search(query):
        queries.append(query)
        return fixture_search(query)

    monkeypatch.setattr("research_compare.fixture_search", search)
    monkeypatch.setattr(sys, "argv", ["research_compare", "both", SAMPLE_TOPIC])
    main()
    reports = json.loads(capsys.readouterr().out)
    assert reports["a"] == reports["b"]
    assert queries == [SAMPLE_TOPIC]


def test_live_cli_shares_exa_results_and_model_request(monkeypatch, capsys):
    topic = "HTTP 缓存验证"
    requests = []
    model_inputs = []

    def post(url, *, headers, json, timeout):
        assert url == "https://api.exa.ai/search"
        assert headers["x-api-key"] == "test-exa"
        requests.append(json)
        return httpx.Response(200, request=httpx.Request("POST", url), json={"results": [
            {"title": hit.title, "url": hit.url, "highlights": [hit.excerpt]} for hit in SAMPLE_HITS
        ]})

    def create(*, messages, **_):
        payload = json.loads(messages[-1]["content"])
        model_inputs.append(payload)
        content = fixture_writer(payload["topic"], payload["evidence"])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])

    settings = SimpleNamespace(is_configured=True, api_key="test-model",
                               base_url="https://api.deepseek.com", model="deepseek-flash")
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setenv("EXA_API_KEY", "test-exa")
    monkeypatch.setattr("research_shared.load_env", lambda: None)
    monkeypatch.setattr("research_shared.get_settings", lambda: settings)
    monkeypatch.setattr("research_shared.httpx.post", post)
    monkeypatch.setattr("research_shared.OpenAI", lambda **_: client)
    monkeypatch.setattr(sys, "argv", ["research_compare", "both", topic, "--live"])
    main()

    reports = json.loads(capsys.readouterr().out)
    assert reports["a"] == reports["b"]
    assert [request["query"] for request in requests] == [topic]
    assert len(model_inputs) == 2 and model_inputs[0] == model_inputs[1]


@pytest.mark.parametrize("invalid, error", [
    ('{"conclusions": []}', "conclusions"),
    (fixture_writer(SAMPLE_TOPIC, [
        {"id": "S99", "excerpt": hit.excerpt} for hit in SAMPLE_HITS
    ]), "未检索到的来源"),
])
def test_report_rejects_incomplete_or_invented_citations(invalid, error):
    context = ResearchContext(fixture_search, lambda *_: invalid, lambda *_, **__: None, lambda: None)
    with pytest.raises(ValueError, match=error):
        context.synthesize(SAMPLE_TOPIC, context.search(SAMPLE_TOPIC))
