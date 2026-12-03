"""记录一次任务运行中的模型调用、工具调用、token 与延迟。"""

from __future__ import annotations

from dataclasses import dataclass, field

from .pricing import estimate_cost


@dataclass
class CallRecord:
    """一次模型调用的用量与耗时；失败时 error 记录原因。"""

    role: str
    latency_s: float
    prompt_tokens: int
    completion_tokens: int
    cache_hit_tokens: int
    cache_miss_tokens: int
    cost_usd: float
    error: str | None = None


@dataclass
class RunMetrics:
    """按任务隔离的计量器，线程内串行更新，不需要加锁。"""

    model_calls: int = 0
    tool_calls: int = 0
    invalid_tool_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cache_hit_tokens: int = 0
    cache_miss_tokens: int = 0
    cost_usd: float = 0.0
    calls: list[CallRecord] = field(default_factory=list)

    def record_call(self, role: str, latency_s: float, usage: object, error: str | None = None) -> CallRecord:
        """累加一次模型调用，返回可审计的记录。"""
        cache_hit, cache_miss, completion, cost = estimate_cost(usage)
        record = CallRecord(
            role=role,
            latency_s=round(latency_s, 3),
            prompt_tokens=_prompt(usage),
            completion_tokens=completion,
            cache_hit_tokens=cache_hit,
            cache_miss_tokens=cache_miss,
            cost_usd=round(cost, 6),
            error=error,
        )
        self.model_calls += 1
        self.prompt_tokens += record.prompt_tokens
        self.completion_tokens += completion
        self.cache_hit_tokens += cache_hit
        self.cache_miss_tokens += cache_miss
        self.cost_usd += cost
        self.calls.append(record)
        return record

    def record_tool_call(self, *, valid: bool = True) -> None:
        """统计工具调用；参数或结果无效时同时计入 invalid。"""
        self.tool_calls += 1
        if not valid:
            self.invalid_tool_calls += 1

    def snapshot(self) -> dict:
        """生成可写入报告的聚合值。"""
        return {
            "model_calls": self.model_calls,
            "tool_calls": self.tool_calls,
            "invalid_tool_calls": self.invalid_tool_calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.prompt_tokens + self.completion_tokens,
            "cache_hit_tokens": self.cache_hit_tokens,
            "cache_miss_tokens": self.cache_miss_tokens,
            "cost_usd": round(self.cost_usd, 6),
        }


def _prompt(usage: object) -> int:
    if usage is None:
        return 0
    if isinstance(usage, dict):
        return int(usage.get("prompt_tokens") or 0)
    return int(getattr(usage, "prompt_tokens", 0) or 0)
