"""通过替身客户端检查真实模式的阶段输入、JSON 解析和费用。"""

import json
import sys
from types import SimpleNamespace

import pytest

from two_agent_capstone.live import LiveBackend
from two_agent_capstone.research import InvalidCompletion, RunMeter


def test_live_backend_keeps_model_fixed_and_passes_only_the_report_to_plan(monkeypatch):
    calls = []
    responses = iter(
        [
            ('{"status":"success"}', SimpleNamespace(prompt_tokens=100, completion_tokens=20, prompt_cache_hit_tokens=40)),
            ('{"steps":["检查命令"]}', None),
            ('{"report":{},"steps":[]}', SimpleNamespace(prompt_tokens=50, completion_tokens=10)),
        ("[]", SimpleNamespace(prompt_tokens=50, completion_tokens=10)),
        ]
    )

    def create(**options):
        calls.append(options)
        content, usage = next(responses)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))], usage=usage)

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    settings = SimpleNamespace(
        is_configured=True,
        api_key="test",
        base_url="https://api.deepseek.com",
        model="deepseek-v4.1-flash",
    )
    monkeypatch.setitem(sys.modules, "agent_common", SimpleNamespace(get_settings=lambda: settings))
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=lambda **_: client, APIError=RuntimeError))

    backend = LiveBackend(input_rate=1, output_rate=3, cache_hit_rate=0.1)
    evidence = [{"id": "S1", "excerpt": "证据原文"}]
    report, cost = backend.complete("research", goal="核对命令", evidence=evidence)
    assert cost == pytest.approx(124 / 1_000_000)
    plan, cost = backend.complete("plan", goal="核对命令", evidence=evidence, report=report)
    assert plan == {"steps": ["检查命令"]}
    assert cost is None
    _, cost = backend.complete("single", goal="核对命令", evidence=evidence)
    assert cost == pytest.approx(80 / 1_000_000)
    meter = RunMeter(backend)
    with pytest.raises(InvalidCompletion, match="JSON 对象"):
        meter.complete("single", goal="核对命令", evidence=evidence)
    assert meter.cost == pytest.approx(80 / 1_000_000)

    payloads = [json.loads(call["messages"][1]["content"]) for call in calls]
    assert payloads[:3] == [
        {"goal": "核对命令", "evidence": evidence},
        {"goal": "核对命令", "report": report},
        {"goal": "核对命令", "evidence": evidence},
    ]
    assert {call["model"] for call in calls} == {"deepseek-flash"}
    assert {call["temperature"] for call in calls} == {0}


def test_invalid_rate_is_rejected_before_any_provider_request():
    with pytest.raises(ValueError, match="单价"):
        LiveBackend(input_rate=float("nan"), output_rate=3, cache_hit_rate=0.1)
