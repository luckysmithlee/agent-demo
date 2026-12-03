"""设计问题：auth、version、trace correlation id，以及 Coordinator 不依赖服务实现的架构约束。"""

from __future__ import annotations

import asyncio
import inspect
import json
from pathlib import Path

import pytest

from contest_intel_network import coordinator as coordinator_module
from contest_intel_network.client import A2AClient, A2AError, RetryPolicy, VersionMismatchError
from contest_intel_network.coordinator import Coordinator
from contest_intel_network.protocol import (
    DISCOVERY_AUDIENCE,
    DISCOVERY_URL,
    PREP_AUDIENCE,
    PREP_URL,
    TASK_ERROR_UNSUPPORTED_SCHEMA,
    VERSION_NOT_SUPPORTED,
)
from contest_intel_network.service import A2AService
from contest_intel_network.technical_prep import PREP_SKILL
from contest_intel_network.transport import HttpRequest

from conftest import SECRET, build_lab, make_token

REQUEST = {"topic": "python", "within_days": 90, "weeks": 4}


def client_for(lab, audience: str, url: str, **kwargs) -> A2AClient:
    """带有效令牌和快速重试策略的客户端。"""
    kwargs.setdefault("retry", RetryPolicy(max_attempts=3, base_delay=0.001, max_delay=0.002))
    return A2AClient(lab.transport, url, token=make_token(audience), **kwargs)


# ---------------------------------------------------------------- auth
def test_agent_card_is_public_and_declares_skill_and_security():
    lab = build_lab()

    async def main():
        client = A2AClient(lab.transport, DISCOVERY_URL)  # 不带令牌
        card = await client.discover()
        await lab.transport.wait_idle()
        return card, lab.transport.exchanges[0]

    card, exchange = asyncio.run(main())
    assert card["skills"][0]["id"] == "discover_contests"
    assert card["skills"][0]["schemaVersions"] == ["1"]
    assert card["security"] == [{"bearerAuth": []}]
    assert "authorization" not in exchange.request.headers
    assert exchange.response.status == 200
    assert exchange.response.headers["etag"] == '"card-1.0.0"'


def test_request_without_token_gets_401_and_is_not_retried():
    lab = build_lab()

    async def main():
        client = A2AClient(lab.transport, DISCOVERY_URL, retry=RetryPolicy(max_attempts=3, base_delay=0.001))
        await client.discover()
        try:
            await client.send_task("discover_contests", {"topic": "python"}, context_id="ctx", idempotency_key="k")
        except A2AError as exc:
            await lab.transport.wait_idle()
            return client, exc
        raise AssertionError("应当抛出 A2AError")

    client, error = asyncio.run(main())
    assert error.http_status == 401
    assert str(error) == "missing"
    assert error.trace_id  # 错误详情带有 trace id，便于检索服务端日志
    assert error.retryable is False
    assert client.last_attempts == 1
    response = lab.transport.exchanges[-1].response
    assert response.headers["www-authenticate"].startswith("Bearer")
    assert lab.discovery.tasks == {}  # 未认证的请求没有创建任务


def test_token_issued_for_other_service_is_rejected():
    lab = build_lab()

    async def main():
        token = make_token(DISCOVERY_AUDIENCE)  # 受众是比赛发现服务
        client = A2AClient(lab.transport, PREP_URL, token=token)
        await client.discover()
        try:
            await client.send_task("build_prep_plan", {"contest": {"contest_id": "x"}}, context_id="ctx")
        except A2AError as exc:
            await lab.transport.wait_idle()
            return exc
        raise AssertionError("应当抛出 A2AError")

    error = asyncio.run(main())
    assert error.http_status == 401
    assert error.trace_id  # 错误详情带有 trace id，便于检索服务端日志
    body = json.loads(lab.transport.exchanges[-1].response.body)
    assert body["error"] == "wrong_audience"


def test_token_without_required_scope_gets_403():
    lab = build_lab()

    async def main():
        token = make_token(PREP_AUDIENCE, scopes={"contests:read"})  # 受众正确，作用域不足
        client = A2AClient(lab.transport, PREP_URL, token=token)
        await client.discover()
        try:
            await client.send_task("build_prep_plan", {"contest": {"contest_id": "x"}}, context_id="ctx")
        except A2AError as exc:
            await lab.transport.wait_idle()
            return exc
        raise AssertionError("应当抛出 A2AError")

    error = asyncio.run(main())
    assert error.http_status == 403
    body = json.loads(lab.transport.exchanges[-1].response.body)
    assert body["error"] == "insufficient_scope"
    assert body["required_scopes"] == ["prep:generate"]


def test_expired_token_gets_401():
    lab = build_lab()

    async def main():
        token = make_token(DISCOVERY_AUDIENCE, ttl=-10)
        client = A2AClient(lab.transport, DISCOVERY_URL, token=token)
        await client.discover()
        try:
            await client.send_task("discover_contests", {"topic": "python"}, context_id="ctx")
        except A2AError as exc:
            await lab.transport.wait_idle()
            return exc
        raise AssertionError("应当抛出 A2AError")

    error = asyncio.run(main())
    assert error.http_status == 401
    assert json.loads(lab.transport.exchanges[-1].response.body)["error"] == "expired"


def test_artifact_download_requires_authentication():
    lab = build_lab()
    # 直接向服务端的处理入口发请求：按引用下载产物与提交任务走同一套认证
    request = HttpRequest("GET", "/artifacts/whatever", {"a2a-version": "1.0"})
    response = asyncio.run(lab.prep.handle(request))
    assert response.status == 401


# ---------------------------------------------------------------- version
def test_unsupported_protocol_version_is_rejected_with_400():
    lab = build_lab()

    async def main():
        client = A2AClient(lab.transport, DISCOVERY_URL, token=make_token(DISCOVERY_AUDIENCE), protocol_version="0.3")
        await client.discover()  # 卡片读取不要求版本
        try:
            await client.send_task("discover_contests", {"topic": "python"}, context_id="ctx")
        except A2AError as exc:
            await lab.transport.wait_idle()
            return client, exc
        raise AssertionError("应当抛出 A2AError")

    client, error = asyncio.run(main())
    assert error.http_status == 400
    assert error.code == VERSION_NOT_SUPPORTED
    assert error.data["supported"] == ["1.0"]
    assert client.last_attempts == 1  # 版本不符不可能自行恢复，不重试
    assert lab.discovery.tasks == {}


def test_discovery_selects_highest_common_protocol_version():
    lab = build_lab()

    async def main():
        client = A2AClient(lab.transport, DISCOVERY_URL, supported_versions=("0.9", "1.0", "1.1"))
        card = await client.discover()
        await lab.transport.wait_idle()
        return client, card

    client, card = asyncio.run(main())
    assert card["supportedProtocolVersions"] == ["1.0"]
    assert client.protocol_version == "1.0"


def test_discovery_fails_fast_when_no_common_protocol_version():
    lab = build_lab()

    class LegacyService(A2AService):
        """只支持旧协议版本的服务。"""

        async def run(self, task, data):  # pragma: no cover - 不会被调用
            return []

    legacy = LegacyService(
        name="legacy", description="", url="http://legacy.local", audience="legacy", required_scopes=frozenset(),
        skills=(PREP_SKILL,), secret=SECRET, supported_versions=("0.9",),
    )
    lab.transport.mount(legacy.card.url, legacy.handle)

    async def main():
        client = A2AClient(lab.transport, legacy.card.url, supported_versions=("1.0",))
        with pytest.raises(VersionMismatchError):
            await client.discover()
        await lab.transport.wait_idle()

    asyncio.run(main())
    assert len(lab.transport.requests(legacy.card.url)) == 1  # 发现阶段即停止，没有提交任务


def test_unsupported_schema_version_is_rejected_without_running():
    lab = build_lab()

    async def main():
        client = client_for(lab, DISCOVERY_AUDIENCE, DISCOVERY_URL)
        await client.discover()
        task = await client.send_task("discover_contests", {"topic": "python"}, context_id="ctx", schema_version="2")
        await lab.transport.wait_idle()
        return task

    task = asyncio.run(main())
    assert task["status"]["state"] == "rejected"
    assert task["status"]["error"]["reason"] == TASK_ERROR_UNSUPPORTED_SCHEMA
    assert task["status"]["error"]["data"]["supported"] == ["1"]
    assert lab.discovery.run_count == 0


# ---------------------------------------------------------------- trace correlation id
def test_trace_id_is_shared_by_every_hop_and_recorded_by_services():
    lab = build_lab()

    async def main():
        report = await Coordinator(lab.transport, tokens=lab.tokens, poll_interval=0.02).run(REQUEST)
        await lab.transport.wait_idle()
        return report

    report = asyncio.run(main())
    trace_id = report.trace_id
    # 每个请求都带 traceparent，trace id 相同，span id 各不相同
    traceparents = [exchange.request.headers["traceparent"] for exchange in lab.transport.exchanges]
    assert traceparents and all(value.split("-")[1] == trace_id for value in traceparents)
    span_ids = [value.split("-")[2] for value in traceparents]
    assert len(set(span_ids)) == len(span_ids)
    # 每个响应都回显 traceparent
    assert all(exchange.response is not None and exchange.response.headers["traceparent"].split("-")[1] == trace_id for exchange in lab.transport.exchanges)
    # 两个服务的日志和任务元数据都记录了同一个 trace id
    for service in (lab.discovery, lab.prep):
        assert service.events and all(event["trace_id"] == trace_id for event in service.events)
        assert all(task.metadata["trace_id"] == trace_id for task in service.tasks.values())


def test_error_response_carries_trace_id():
    lab = build_lab()

    async def main():
        client = client_for(lab, DISCOVERY_AUDIENCE, DISCOVERY_URL)
        await client.discover()
        try:
            await client.get_task("does-not-exist")
        except A2AError as exc:
            await lab.transport.wait_idle()
            return client, exc
        raise AssertionError("应当抛出 A2AError")

    client, error = asyncio.run(main())
    assert error.trace_id == client.trace_id


# ---------------------------------------------------------------- 架构约束
def test_coordinator_does_not_reference_service_implementations():
    source = Path(inspect.getfile(coordinator_module)).read_text(encoding="utf-8")
    for forbidden in ("contest_discovery", "technical_prep", "ContestDiscoveryService", "TechnicalPrepService"):
        assert forbidden not in source, f"Coordinator 不应引用 {forbidden}"
    imported = {value for value in vars(coordinator_module).values() if inspect.ismodule(value)}
    assert not any("contest_discovery" in mod.__name__ or "technical_prep" in mod.__name__ for mod in imported)
