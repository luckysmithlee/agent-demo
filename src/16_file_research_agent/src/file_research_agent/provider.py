"""将仓库的 DeepSeek 配置接到研究循环并保留每轮实际用量。"""

from collections.abc import Callable
from urllib.parse import urlsplit

from agent_common import get_settings
from openai import APIError, OpenAI

from .runtime import ModelTurn


def build_model() -> Callable[[list[dict[str, str]]], ModelTurn]:
    """创建 OpenAI 兼容的单轮调用；配置或 API 失败时抛出可读错误。"""
    settings = get_settings()
    if not settings.is_configured:
        raise RuntimeError("请在仓库根目录的 .env 中配置 DEEPSEEK_API_KEY")
    client = OpenAI(api_key=settings.api_key, base_url=settings.base_url, timeout=40, max_retries=0)
    model = settings.model
    official = urlsplit(settings.base_url).hostname == "api.deepseek.com"
    # 官方端点兼容仓库旧模型名，自定义网关保留原有模型配置。
    if official and model == "deepseek-v4.1-flash":
        model = "deepseek-flash"
    options = {"extra_body": {"thinking": {"type": "disabled"}}} if official else {}

    def complete(messages: list[dict[str, str]]) -> ModelTurn:
        try:
            response = client.chat.completions.create(
                model=model,
                messages=messages,
                response_format={"type": "json_object"},
                temperature=0,
                max_tokens=2500,
                **options,
            )
        except APIError as exc:
            status = getattr(exc, "status_code", None)
            detail = f"HTTP {status}" if status else type(exc).__name__
            raise RuntimeError(f"模型调用失败（{detail}）") from exc
        content = response.choices[0].message.content if response.choices else ""
        usage = response.usage
        return ModelTurn(content or "", usage.total_tokens if usage else None)

    return complete
