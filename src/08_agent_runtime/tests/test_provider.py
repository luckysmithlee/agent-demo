"""验证模型适配器将运行时上下文交给模型并要求 JSON 决策。"""

from types import SimpleNamespace

import pytest

from agent_runtime import provider


def test_completer_forwards_context(monkeypatch):
    captured = {}

    def create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"kind":"final"}'))])

    monkeypatch.setattr(provider, "get_settings", lambda: SimpleNamespace(
        is_configured=True, api_key="test", base_url="https://api.deepseek.com", model="deepseek-v4.1-flash"
    ))
    monkeypatch.setattr(provider, "OpenAI", lambda **kwargs: SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    ))
    assert provider.build_completer()("测试上下文") == '{"kind":"final"}'
    assert captured["model"] == "deepseek-flash"
    assert captured["messages"][-1]["content"] == "测试上下文"
    assert captured["response_format"] == {"type": "json_object"}


def test_completer_requires_config(monkeypatch):
    monkeypatch.setattr(provider, "get_settings", lambda: SimpleNamespace(is_configured=False))
    with pytest.raises(RuntimeError, match="DEEPSEEK_API_KEY"):
        provider.build_completer()
