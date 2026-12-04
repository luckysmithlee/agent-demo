import json
from io import BytesIO
from types import SimpleNamespace

import pytest

from technical_research import SearchHit, providers


@pytest.mark.parametrize("enable_search", [True, False])
@pytest.mark.parametrize(
    ("host", "expected"),
    [("api.deepseek.com", "deepseek-flash"), ("gateway.example.org", "deepseek-v4.1-flash")],
)
def test_request_model_and_tools_for_official_endpoint_and_custom_gateway(monkeypatch, host, expected, enable_search):
    settings = SimpleNamespace(
        is_configured=True, api_key="test-key", model="deepseek-v4.1-flash", base_url=f"https://{host}",
    )

    def create(**kwargs):
        assert kwargs["model"] == expected
        if enable_search:
            assert kwargs["tools"] == [providers.SEARCH_TOOL]
        else:
            assert "tools" not in kwargs
        message = SimpleNamespace(model_dump=lambda **_: {"content": "{}"})
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(providers, "get_settings", lambda: settings)
    monkeypatch.setattr(providers, "OpenAI", lambda **_: client)
    complete = providers.build_completer() if enable_search else providers.build_completer(enable_search=False)
    assert complete([]) == {"content": "{}"}


@pytest.mark.parametrize(
    ("host", "expected"),
    [("api.deepseek.com", "deepseek-flash"), ("gateway.example.org", "deepseek-v4.1-flash")],
)
def test_effective_model_reports_the_name_actually_sent(host, expected):
    """评测报告要记录真实使用的模型，因此改写规则必须能单独查询。"""
    settings = SimpleNamespace(model="deepseek-v4.1-flash", base_url=f"https://{host}")
    assert providers.effective_model(settings) == expected


@pytest.mark.parametrize("event_stream", [False, True])
def test_search_parses_evidence_from_exa_json_and_event_stream(monkeypatch, event_stream):
    response = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "result": {"content": [{
            "type": "text",
            "text": (
                "Title: Python 教程\nURL: https://docs.python.org/3/tutorial/classes.html\n"
                "Highlights: 生成器按需执行。\n\n---\n\n"
                "Title: PEP 255\nURL: https://peps.python.org/pep-0255/\nText: 生成器保存执行状态。\n\n---\n\n"
                "Title: 缺少证据\nURL: https://example.org/missing"
            ),
        }]},
    })
    if event_stream:
        response = f'event: message\ndata: {{"jsonrpc":"2.0","id":0}}\n\nevent: message\ndata: {response}\n\n'

    def open_response(request, timeout):
        assert json.loads(request.data)["params"]["arguments"]["query"] == "Python 生成器"
        return BytesIO(response.encode())

    monkeypatch.setattr(providers, "urlopen", open_response)

    assert providers.search_web("Python 生成器") == [
        SearchHit("Python 教程", "https://docs.python.org/3/tutorial/classes.html", "生成器按需执行。"),
        SearchHit("PEP 255", "https://peps.python.org/pep-0255/", "生成器保存执行状态。"),
    ]
