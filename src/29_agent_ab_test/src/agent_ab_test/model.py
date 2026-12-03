"""统一的模型调用入口：真实 DeepSeek 与测试用脚本模型都返回消息 dict。"""

from __future__ import annotations

import time
from typing import Protocol
from urllib.parse import urlsplit

from agent_common import get_settings
from openai import APIError, OpenAI

from .metrics import RunMetrics


class Model(Protocol):
    """两条链路依赖的最小模型接口。"""

    def complete(
        self,
        messages: list[dict],
        *,
        role: str,
        tools: list[dict] | None = None,
    ) -> dict: ...


class LiveModel:
    """调用 DeepSeek 对话接口，并记录延迟、token 与成本。"""

    def __init__(self, metrics: RunMetrics, *, model: str | None = None, timeout: int = 45) -> None:
        settings = get_settings()
        if not settings.is_configured:
            raise RuntimeError("请在仓库根目录的 .env 中配置 DEEPSEEK_API_KEY")
        # 对 429/5xx/连接错误做少量指数退避重试，避免一次瞬时故障被永久计为该架构的失败；
        # 重试等待会计入该次调用的延迟，这是用少量延迟噪声换取结论可信的取舍。
        self.client = OpenAI(api_key=settings.api_key, base_url=settings.base_url, timeout=timeout, max_retries=2)
        self.model = model or settings.model
        # 官方端点用新模型名；自定义网关可以继续配置自己的别名。
        if urlsplit(settings.base_url).hostname == "api.deepseek.com" and self.model == "deepseek-v4.1-flash":
            self.model = "deepseek-flash"
        self.metrics = metrics

    def complete(
        self,
        messages: list[dict],
        *,
        role: str,
        tools: list[dict] | None = None,
    ) -> dict:
        options = {
            "model": self.model,
            "messages": messages,
            "response_format": {"type": "json_object"},
            "extra_body": {"thinking": {"type": "disabled"}},
            "temperature": 0,
            "max_tokens": 2200,
        }
        if tools:
            options["tools"] = tools
            options["tool_choice"] = "auto"
        started = time.perf_counter()
        try:
            response = self.client.chat.completions.create(**options)
        except APIError as exc:
            status = getattr(exc, "status_code", None)
            detail = f"HTTP {status}" if status else type(exc).__name__
            self.metrics.record_call(role, time.perf_counter() - started, None, error=detail)
            raise RuntimeError(f"DeepSeek 模型调用失败（{detail}）") from exc
        latency = time.perf_counter() - started
        self.metrics.record_call(role, latency, response.usage)
        if not response.choices:
            raise RuntimeError("DeepSeek 模型未返回候选结果")
        return response.choices[0].message.model_dump(exclude_none=True)


class ScriptedModel:
    """按角色预置消息队列的测试模型，避免测试依赖网络。"""

    def __init__(self, script: dict[str, list[dict]], metrics: RunMetrics | None = None) -> None:
        self.script = {role: list(rows) for role, rows in script.items()}
        self.metrics = metrics
        self.calls: list[tuple[str, list[dict]]] = []

    def complete(
        self,
        messages: list[dict],
        *,
        role: str,
        tools: list[dict] | None = None,
    ) -> dict:
        self.calls.append((role, messages))
        rows = self.script.get(role)
        if not rows:
            raise RuntimeError(f"脚本模型没有为角色 {role} 预置响应")
        message = rows.pop(0) if len(rows) > 1 else rows[0]
        if self.metrics is not None:
            self.metrics.record_call(role, 0.01, {"prompt_tokens": 100, "completion_tokens": 50})
        return message


def tool_message(call_id: str, name: str, arguments: str, content: str = "") -> dict:
    """构造一个工具调用消息，便于测试和脚本化。"""
    return {
        "role": "assistant",
        "content": content,
        "tool_calls": [{"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}],
    }


def text_message(content: str) -> dict:
    """构造一个纯文本/JSON 文本消息。"""
    return {"role": "assistant", "content": content}


# 模型工厂 ModelFactory 以及脚本/真实模型的选择统一放在 experiment.py。
