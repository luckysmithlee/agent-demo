"""设计问题：task id、timeout、cancellation。"""

from __future__ import annotations

import asyncio
import json

import pytest

from contest_intel_network.client import A2AClient, A2AError, RetryPolicy, RequestTimeout
from contest_intel_network.coordinator import Coordinator
from contest_intel_network.protocol import (
    CANCELED,
    COMPLETED,
    DISCOVERY_AUDIENCE,
    DISCOVERY_URL,
    INVALID_PARAMS,
    PREP_URL,
    TASK_ERROR_TIMEOUT,
    TASK_NOT_CANCELABLE,
    TASK_NOT_FOUND,
)
from contest_intel_network.transport import ConnectionDropped

from conftest import build_lab, make_token

DISCOVERY_INPUT = {"topic": "python", "within_days": 90}


def client_for(lab, **kwargs) -> A2AClient:
    """带有效令牌的客户端；默认只尝试一次，便于单独观察每次请求的结果。"""
    kwargs.setdefault("retry", RetryPolicy(max_attempts=1))
    return A2AClient(lab.transport, DISCOVERY_URL, token=make_token(DISCOVERY_AUDIENCE), **kwargs)


def deadline(seconds: float = 5.0) -> float:
    return asyncio.get_running_loop().time() + seconds


# ---------------------------------------------------------------- task id
def test_task_id_is_server_generated_and_unique():
    lab = build_lab()

    async def main():
        client = client_for(lab)
        await client.discover()
        first = await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx", idempotency_key="key-1")
        second = await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx", idempotency_key="key-2")
        await lab.transport.wait_idle()
        return client, first, second

    client, first, second = asyncio.run(main())
    assert first["id"] != second["id"]
    for task, key in ((first, "key-1"), (second, "key-2")):
        assert len(task["id"]) == 32 and task["id"].isalnum()
        assert task["id"] != key  # 任务 ID 不是客户端提供的幂等键
        assert task["contextId"] == "ctx"
    # 任务 ID 也不是 JSON-RPC 请求 id：请求 id 只用于把一次响应和请求对上
    request_ids = {json.loads(request.body)["id"] for request in lab.transport.requests(DISCOVERY_URL, path="/")}
    assert not request_ids & {first["id"], second["id"]}
    assert len(request_ids) == 2


def test_same_idempotency_key_returns_same_task_without_running_twice():
    lab = build_lab()

    async def main():
        client = client_for(lab)
        await client.discover()
        first = await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx", idempotency_key="key")
        again = await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx", idempotency_key="key")
        final = await client.wait_until_terminal(first["id"], deadline=deadline())
        await lab.transport.wait_idle()
        return again, final

    again, final = asyncio.run(main())
    assert again["id"] == final["id"]
    assert len(lab.discovery.tasks) == 1
    assert lab.discovery.run_count == 1  # 幂等命中时业务逻辑不再执行


def test_idempotency_key_reused_for_different_input_is_rejected():
    lab = build_lab()

    async def main():
        client = client_for(lab)
        await client.discover()
        await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx", idempotency_key="key")
        with pytest.raises(A2AError) as exc_info:
            await client.send_task("discover_contests", {"topic": "ai", "within_days": 90}, context_id="ctx", idempotency_key="key")
        await lab.transport.wait_idle()
        return exc_info.value

    error = asyncio.run(main())
    assert error.code == INVALID_PARAMS
    assert error.data["reason"] == "IDEMPOTENCY_CONFLICT"


def test_unknown_task_is_404_task_not_found():
    lab = build_lab()

    async def main():
        client = client_for(lab)
        await client.discover()
        with pytest.raises(A2AError) as exc_info:
            await client.get_task("no-such-task")
        await lab.transport.wait_idle()
        return exc_info.value

    error = asyncio.run(main())
    assert error.http_status == 404
    assert error.code == TASK_NOT_FOUND


# ---------------------------------------------------------------- timeout
def test_server_side_task_timeout_fails_the_task():
    lab = build_lab(discovery_work_duration=0.5, discovery_task_timeout=0.05)

    async def main():
        client = client_for(lab)
        await client.discover()
        task = await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx")
        final = await client.wait_until_terminal(task["id"], deadline=deadline())
        await lab.transport.wait_idle()
        return final

    final = asyncio.run(main())
    assert final["status"]["state"] == "failed"
    assert final["status"]["error"]["reason"] == TASK_ERROR_TIMEOUT
    assert lab.discovery.interrupted == 1  # 超时后服务端停止了业务代码


def test_client_request_timeout_does_not_mean_the_task_failed():
    """提交请求的响应在路上被延迟：客户端超时，但服务端其实已经创建了任务。"""
    lab = build_lab()
    lab.transport.stall_next(DISCOVERY_URL, 0.2, path="/")

    async def main():
        client = client_for(lab, request_timeout=0.05)
        await client.discover()
        with pytest.raises(RequestTimeout):
            await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx", idempotency_key="key")
        assert len(lab.discovery.tasks) == 1  # 服务端已经创建任务
        task_id = next(iter(lab.discovery.tasks))
        # 调用方不知道任务 ID，只能用同一个幂等键重新提交；服务端返回同一个任务
        again = await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx", idempotency_key="key")
        await lab.transport.wait_idle()
        return task_id, again

    task_id, again = asyncio.run(main())
    assert again["id"] == task_id
    assert lab.discovery.run_count == 1


def test_coordinator_cancels_task_when_wait_budget_runs_out():
    lab = build_lab(discovery_work_duration=5.0)

    async def main():
        coordinator = Coordinator(lab.transport, tokens=lab.tokens, budget=0.15, poll_interval=0.02)
        report = await coordinator.run({"topic": "python", "within_days": 90})
        await asyncio.sleep(0.01)  # 让取消传到业务代码
        await lab.transport.wait_idle()
        return report

    report = asyncio.run(main())
    assert report.status == "failed"
    assert report.error.startswith("deadline_exceeded")
    step = report.steps[0]
    assert step.state == CANCELED
    assert step.polls >= 1
    assert lab.discovery.tasks[step.task_id].state == CANCELED
    assert lab.discovery.interrupted == 1
    assert lab.transport.requests(PREP_URL, path="/") == []  # 没有向 C 提交任务


# ---------------------------------------------------------------- cancellation
def test_cancel_stops_the_worker_and_is_idempotent():
    lab = build_lab(discovery_work_duration=5.0)

    async def main():
        client = client_for(lab)
        await client.discover()
        task = await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx")
        first = await client.cancel_task(task["id"])
        second = await client.cancel_task(task["id"])
        await asyncio.sleep(0.01)
        await lab.transport.wait_idle()
        return first, second

    first, second = asyncio.run(main())
    assert first["status"]["state"] == CANCELED
    assert second["status"]["state"] == CANCELED  # 重复取消直接返回当前状态，不报错
    assert first["artifacts"] == []
    assert lab.discovery.interrupted == 1
    assert lab.discovery.run_count == 1


def test_cancel_after_completion_is_rejected():
    lab = build_lab()

    async def main():
        client = client_for(lab)
        await client.discover()
        task = await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx")
        final = await client.wait_until_terminal(task["id"], deadline=deadline())
        with pytest.raises(A2AError) as exc_info:
            await client.cancel_task(task["id"])
        await lab.transport.wait_idle()
        return final, exc_info.value

    final, error = asyncio.run(main())
    assert final["status"]["state"] == COMPLETED
    assert error.http_status == 400
    assert error.code == TASK_NOT_CANCELABLE


def test_cancel_racing_with_completion_leaves_a_consistent_state():
    """取消与完成同时到达时，无论谁先到，任务最终只处于一个终态，且产物与状态一致。"""
    lab = build_lab(discovery_work_duration=0.02)

    async def main():
        client = client_for(lab)
        await client.discover()
        task = await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx")
        await asyncio.sleep(0.02)  # 让任务有机会完成
        try:
            await client.cancel_task(task["id"])
        except A2AError as exc:
            assert exc.code == TASK_NOT_CANCELABLE
        await lab.transport.wait_idle()
        return lab.discovery.tasks[task["id"]]

    final = asyncio.run(main())
    assert final.state in (COMPLETED, CANCELED)
    assert bool(final.artifacts) == (final.state == COMPLETED)


def test_submit_without_idempotency_key_after_connection_drop_creates_no_task():
    lab = build_lab()
    lab.transport.drop_next(DISCOVERY_URL, path="/")

    async def main():
        client = client_for(lab)
        await client.discover()
        with pytest.raises(ConnectionDropped):
            await client.send_task("discover_contests", DISCOVERY_INPUT, context_id="ctx")
        await lab.transport.wait_idle()

    asyncio.run(main())
    assert lab.discovery.tasks == {}
