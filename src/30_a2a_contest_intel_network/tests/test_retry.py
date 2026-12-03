"""设计问题：retry。"""

from __future__ import annotations

import asyncio
import random
import time

import pytest

from contest_intel_network.client import A2AClient, A2AError, RetryPolicy, backoff_delays
from contest_intel_network.coordinator import Coordinator
from contest_intel_network.protocol import DISCOVERY_AUDIENCE, DISCOVERY_URL, TASK_NOT_FOUND
from contest_intel_network.transport import ConnectionDropped

from conftest import build_lab, make_token

DISCOVERY_INPUT = {"topic": "python", "within_days": 90}

FAST = RetryPolicy(max_attempts=3, base_delay=0.001, max_delay=0.002)


class FixedRng:
    """random() 恒定返回 0.5 的随机源，使抖动系数固定为 1.0，便于核对退避序列。"""

    def __init__(self, value: float = 0.5) -> None:
        self.value = value

    def random(self) -> float:
        return self.value


def client_for(lab, **kwargs) -> A2AClient:
    kwargs.setdefault("retry", FAST)
    return A2AClient(lab.transport, DISCOVERY_URL, token=make_token(DISCOVERY_AUDIENCE), **kwargs)


# ---------------------------------------------------------------- 退避策略
def test_backoff_grows_exponentially_and_is_capped():
    policy = RetryPolicy(max_attempts=7, base_delay=0.1, max_delay=1.0)
    delays = list(backoff_delays(policy, FixedRng()))
    assert delays == pytest.approx([0.1, 0.2, 0.4, 0.8, 1.0, 1.0])
    assert len(delays) == policy.max_attempts - 1


def test_backoff_applies_jitter_within_bounds():
    policy = RetryPolicy(max_attempts=5, base_delay=0.1, max_delay=10.0)
    rng = random.Random(12345)
    for attempt, delay in enumerate(backoff_delays(policy, rng)):
        expected = policy.base_delay * (2**attempt)
        assert 0.5 * expected <= delay <= 1.5 * expected  # 抖动系数在 0.5 到 1.5 之间


# ---------------------------------------------------------------- 哪些调用可以重试
def test_read_is_retried_after_connection_drop():
    lab = build_lab()

    async def main():
        client = client_for(lab)
        await client.discover()
        task = await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx", idempotency_key="key")
        lab.transport.drop_next(DISCOVERY_URL, path="/")  # 只影响接下来的一次请求
        fetched = await client.get_task(task["id"])
        await lab.transport.wait_idle()
        return client, fetched

    client, fetched = asyncio.run(main())
    assert client.last_attempts == 2
    assert fetched["id"] == next(iter(lab.discovery.tasks))


def test_submit_with_idempotency_key_is_retried_without_duplicate_task():
    lab = build_lab()
    lab.transport.drop_next(DISCOVERY_URL, path="/")  # 第一次提交在途中丢失

    async def main():
        client = client_for(lab)
        await client.discover()
        task = await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx", idempotency_key="key")
        attempts = client.last_attempts  # 紧随提交读取；之后的轮询会覆盖这个计数
        await client.wait_until_terminal(task["id"], deadline=asyncio.get_running_loop().time() + 5)
        await lab.transport.wait_idle()
        return attempts, task

    attempts, task = asyncio.run(main())
    assert attempts == 2
    assert len(lab.discovery.tasks) == 1
    assert lab.discovery.run_count == 1


def test_submit_without_idempotency_key_is_not_retried():
    lab = build_lab()
    lab.transport.drop_next(DISCOVERY_URL, path="/")

    async def main():
        client = client_for(lab)
        await client.discover()
        with pytest.raises(ConnectionDropped):
            await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx")
        await lab.transport.wait_idle()
        return client

    client = asyncio.run(main())
    assert client.last_attempts == 1  # 没有幂等键就无法安全重试：可能创建重复任务
    assert len(lab.transport.requests(DISCOVERY_URL, path="/")) == 1


# ---------------------------------------------------------------- 哪些错误可以重试
def test_503_is_retried_until_success():
    lab = build_lab()
    lab.transport.fail_next(DISCOVERY_URL, 503, path="/")

    async def main():
        client = client_for(lab, retry=RetryPolicy(max_attempts=3, base_delay=0.001, max_delay=0.004))
        await client.discover()
        task = await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx", idempotency_key="key")
        await lab.transport.wait_idle()
        return client, task

    client, task = asyncio.run(main())
    assert client.last_attempts == 2
    assert task["status"]["state"] == "working"
    assert len(lab.transport.requests(DISCOVERY_URL, path="/")) == 2


def test_retry_after_header_is_honoured_but_capped():
    lab = build_lab()
    lab.transport.fail_next(DISCOVERY_URL, 503, path="/")  # 故障响应带 Retry-After: 1

    async def main():
        client = client_for(lab, retry=RetryPolicy(max_attempts=3, base_delay=0.001, max_delay=0.05))
        await client.discover()
        started = time.monotonic()
        await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx", idempotency_key="key")
        await lab.transport.wait_idle()
        return time.monotonic() - started

    elapsed = asyncio.run(main())
    # Retry-After 要求等 1 秒，但退避上限是 0.05 秒：等待时间受上限约束
    assert 0.045 <= elapsed < 0.5


def test_retry_budget_exhausted_raises_last_error():
    lab = build_lab()
    lab.transport.drop_next(DISCOVERY_URL, times=3, path="/")

    async def main():
        client = client_for(lab)
        await client.discover()
        with pytest.raises(ConnectionDropped):
            await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx", idempotency_key="key")
        await lab.transport.wait_idle()
        return client

    client = asyncio.run(main())
    assert client.last_attempts == 3
    assert len(lab.transport.requests(DISCOVERY_URL, path="/")) == 3


def test_4xx_errors_are_never_retried():
    lab = build_lab()

    async def main():
        client = client_for(lab, retry=RetryPolicy(max_attempts=5, base_delay=0.001))
        await client.discover()
        with pytest.raises(A2AError) as exc_info:
            await client.get_task("no-such-task")
        await lab.transport.wait_idle()
        return client, exc_info.value

    client, error = asyncio.run(main())
    assert error.code == TASK_NOT_FOUND
    assert client.last_attempts == 1


def test_cancel_is_retried_safely():
    lab = build_lab(discovery_work_duration=5.0)

    async def main():
        client = client_for(lab)
        await client.discover()
        task = await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx")
        lab.transport.drop_next(DISCOVERY_URL, path="/")
        canceled = await client.cancel_task(task["id"])
        await asyncio.sleep(0.01)
        await lab.transport.wait_idle()
        return client, canceled

    client, canceled = asyncio.run(main())
    assert client.last_attempts == 2
    assert canceled["status"]["state"] == "canceled"


# ---------------------------------------------------------------- 端到端
def test_coordinator_records_retry_attempts_and_keeps_single_task():
    lab = build_lab()
    lab.transport.drop_next(DISCOVERY_URL, path="/")

    async def main():
        coordinator = Coordinator(lab.transport, tokens=lab.tokens, poll_interval=0.02, retry=FAST)
        report = await coordinator.run({"topic": "python", "within_days": 90, "weeks": 4})
        await lab.transport.wait_idle()
        return report

    report = asyncio.run(main())
    assert report.status == "ok"
    assert report.steps[0].attempts == 2
    assert report.steps[1].attempts == 1
    assert len(lab.discovery.tasks) == 1
