"""按 DeepSeek 公开价格估算单次调用的美元成本。

价格来自官方「模型 & 价格」页（2026-12 查询），单位为每百万 token 的美元价：
deepseek-flash 空闲时段输入缓存未命中 0.15、缓存命中 0.003、输出 0.60。
高峰时段价格翻倍；本实验统一使用空闲时段口径，避免不同时段不可比。
参考：https://api-docs.deepseek.com/zh-cn/quick_start/pricing/
"""

from __future__ import annotations

PRICE_PER_MILLION = {
    "input_cache_hit": 0.003,
    "input_cache_miss": 0.15,
    "output": 0.60,
}


def _get(usage: object, name: str) -> int:
    """兼容 OpenAI SDK 对象与 dict 两种 usage 形态。"""
    if usage is None:
        return 0
    if isinstance(usage, dict):
        return int(usage.get(name) or 0)
    return int(getattr(usage, name, 0) or 0)


def estimate_cost(usage: object) -> tuple[int, int, int, float]:
    """返回（输入缓存命中、输入缓存未命中、输出、美元成本）。

    DeepSeek 的 usage 同时给出 prompt_tokens 与 prompt_cache_hit/miss_tokens。
    若网关没有拆分缓存字段，则把全部输入按未命中计价，避免低估成本。
    """
    prompt = _get(usage, "prompt_tokens")
    completion = _get(usage, "completion_tokens")
    cache_hit = _get(usage, "prompt_cache_hit_tokens")
    cache_miss = _get(usage, "prompt_cache_miss_tokens")
    if cache_hit + cache_miss == 0 and prompt:
        cache_miss = prompt
    cost = (
        cache_hit / 1_000_000 * PRICE_PER_MILLION["input_cache_hit"]
        + cache_miss / 1_000_000 * PRICE_PER_MILLION["input_cache_miss"]
        + completion / 1_000_000 * PRICE_PER_MILLION["output"]
    )
    return cache_hit, cache_miss, completion, cost
