"""把仓库的 DeepSeek 配置接到修复循环。模型配置读取仓库根目录的 .env。"""

from math import isfinite
from urllib.parse import urlsplit

from agent_common import get_settings
from openai import APIError, OpenAI

from .runtime import Model, ModelTurn


def build_model(*, prices: tuple[float, float] | None = None) -> Model:
    """创建模型适配器。提供输入、输出百万 token 单价时，按实际用量估算美元成本。"""
    if prices is not None and any(not isfinite(price) or price < 0 for price in prices):
        raise ValueError("单价必须是非负有限数")
    settings = get_settings()
    if not settings.is_configured:
        raise RuntimeError("请在仓库根目录的 .env 中配置 DEEPSEEK_API_KEY")
    client = OpenAI(api_key=settings.api_key, base_url=settings.base_url, timeout=120, max_retries=0)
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
                # 补丁和新测试文件都在一次回复里，输出预算比文件研究更宽
                max_tokens=4000,
                **options,
            )
        except APIError as exc:
            status = getattr(exc, "status_code", None)
            detail = f"HTTP {status}" if status else type(exc).__name__
            raise RuntimeError(f"模型调用失败（{detail}）") from exc
        content = response.choices[0].message.content if response.choices else ""
        usage = response.usage
        cost = None
        if usage is not None and prices is not None:
            input_price, output_price = prices
            cost = (usage.prompt_tokens * input_price + usage.completion_tokens * output_price) / 1_000_000
        return ModelTurn(content or "", usage.total_tokens if usage else None, cost_usd=cost)

    return complete
