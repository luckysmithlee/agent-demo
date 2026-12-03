"""A2A 客户端：发现能力、提交任务、轮询状态、下载产物，并集中处理认证、超时、重试和大小限制。

Coordinator 只通过本模块与远端 Agent 交互。请求头都在这里注入：Authorization、A2A-Version、
traceparent 和 Idempotency-Key，业务代码不需要（也不应该）手动拼接它们。
"""

from __future__ import annotations

import asyncio
import json
import random
from dataclasses import dataclass
from typing import Any, Iterator

from .protocol import (
    AGENT_CARD_PATH,
    MAX_RESPONSE_BYTES,
    METHOD_CANCEL,
    METHOD_GET,
    METHOD_SEND,
    PROTOCOL_VERSION,
    SUPPORTED_VERSIONS,
    TERMINAL_STATES,
    build_message,
    decode_response,
    encode_request,
    format_traceparent,
    new_id,
    new_span_id,
    new_trace_id,
    sha256_hex,
)
from .transport import HttpRequest, HttpResponse, RequestTimeout, Transport, TransportError


class A2AError(Exception):
    """服务端返回了错误响应（HTTP 4xx/5xx 或 JSON-RPC error）。"""

    def __init__(
        self,
        message: str,
        *,
        http_status: int,
        code: int | None = None,
        data: dict[str, Any] | None = None,
        retryable: bool = False,
        trace_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.data = data or {}
        self.retryable = retryable
        self.trace_id = trace_id


class ResponseTooLargeError(A2AError):
    """响应体超过客户端设定的上限。"""


class ArtifactIntegrityError(A2AError):
    """下载到的产物与声明的 sha256 不一致，内容可能损坏或被篡改。"""


class VersionMismatchError(Exception):
    """双方没有共同的协议版本，调用在发现阶段就应停止。"""


class TaskDeadlineExceeded(Exception):
    """等待任务结束的时间已用完。任务本身可能仍在远端运行，调用方需要决定是否取消它。"""


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(piece) for piece in version.split("."))


@dataclass(frozen=True)
class RetryPolicy:
    """重试策略。`max_attempts` 是总尝试次数（含第一次）；等待时长在 base_delay 与 max_delay 之间按指数增长。"""

    max_attempts: int = 3
    base_delay: float = 0.2
    max_delay: float = 2.0
    retryable_statuses: frozenset[int] = frozenset({429, 502, 503, 504})


def backoff_delays(policy: RetryPolicy, rng: random.Random) -> Iterator[float]:
    """依次生成最多 max_attempts-1 个等待时长。

    等待时长 = min(base × 2^n, max) × 0.5 ~ 1.5 的随机数，再以 max 封顶。指数增长给服务端留出
    恢复时间；随机抖动让大量客户端不会在同一时刻一起重试，避免重试风暴。
    """
    for attempt in range(policy.max_attempts - 1):
        capped = min(policy.base_delay * (2**attempt), policy.max_delay)
        yield min(capped * (0.5 + rng.random()), policy.max_delay)


class A2AClient:
    """面向单个远端 Agent 的客户端。每个实例持有自己的令牌、重试策略和协议版本。"""

    def __init__(
        self,
        transport: Transport,
        base_url: str,
        *,
        token: str | None = None,
        protocol_version: str | None = None,
        supported_versions: tuple[str, ...] = SUPPORTED_VERSIONS,
        retry: RetryPolicy | None = None,
        request_timeout: float = 5.0,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
        max_download_bytes: int = MAX_RESPONSE_BYTES,
        trace_id: str | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self.transport = transport
        self.base_url = base_url
        self.token = token
        self.supported_versions = supported_versions
        self._protocol_version = protocol_version  # None 表示发现卡片后自动选择
        self.retry = retry or RetryPolicy()
        self.request_timeout = request_timeout
        # 两道客户端上限与服务端的内联上限（MAX_ARTIFACT_BYTES）由不同的一方配置，互不替代：
        # max_response_bytes 兜底普通响应；max_download_bytes 限制按引用下载的产物，通常大得多。
        self.max_response_bytes = max_response_bytes
        self.max_download_bytes = max_download_bytes
        self.trace_id = trace_id or new_trace_id()
        self.rng = rng or random.Random()
        self.card: dict[str, Any] | None = None
        self.last_attempts = 0  # 最近一次调用实际发出的请求数
        self.last_polls = 0  # 最近一次等待终态时轮询的次数
        self.spans: list[str] = []  # 每次请求对应的 span id

    # ------------------------------------------------------------------ 公开方法
    async def discover(self) -> dict[str, Any]:
        """读取 Agent Card 并选择双方都支持的最高协议版本。调用方应先发现能力，再提交任务。"""
        response = await self._exchange("GET", AGENT_CARD_PATH, retry_safe=True)
        if response.status >= 400:
            raise self._error(response)
        card = response.json()
        offered = card.get("supportedProtocolVersions") or [card.get("protocolVersion")]
        common = [version for version in offered if version in self.supported_versions]
        if not common:
            raise VersionMismatchError(f"{self.base_url} 支持协议版本 {offered}，客户端支持 {list(self.supported_versions)}")
        if self._protocol_version is None:
            self._protocol_version = max(common, key=_version_key)
        self.card = card
        return card

    @property
    def protocol_version(self) -> str:
        return self._protocol_version or PROTOCOL_VERSION

    async def send_task(
        self,
        skill_id: str,
        data: dict[str, Any],
        *,
        context_id: str,
        idempotency_key: str | None = None,
        schema_version: str = "1",
    ) -> dict[str, Any]:
        """提交任务，返回服务端生成的任务（通常处于 working 状态）。

        提交会创建任务，属于有副作用的调用。只有携带幂等键时才允许自动重试：重试请求会命中
        服务端的幂等记录并返回同一个任务，而不是再创建一个。
        """
        params = {"message": build_message(skill_id, data, schema_version), "contextId": context_id}
        task = await self._rpc(METHOD_SEND, params, idempotency_key=idempotency_key, retry_safe=bool(idempotency_key))
        if task.get("kind") != "task":
            raise A2AError("message/send 没有返回任务", http_status=200)
        return task

    async def get_task(self, task_id: str) -> dict[str, Any]:
        """查询任务状态。只读调用，可以安全重试。"""
        return await self._rpc(METHOD_GET, {"id": task_id}, retry_safe=True)

    async def cancel_task(self, task_id: str) -> dict[str, Any]:
        """请求取消任务。取消本身是幂等的，可以安全重试。"""
        return await self._rpc(METHOD_CANCEL, {"id": task_id}, retry_safe=True)

    async def wait_until_terminal(self, task_id: str, *, deadline: float, poll_interval: float = 0.1) -> dict[str, Any]:
        """轮询任务直到进入终态；超过 deadline 仍未结束则抛出 TaskDeadlineExceeded。

        轮询间隔每次放大 1.5 倍（上限 1 秒）：刚提交时多查几次以尽快拿到结果，任务较慢时减少
        无效请求。deadline 是调用方的等待预算，与任务在服务端的处理时限无关。
        """
        loop = asyncio.get_running_loop()
        self.last_polls = 0
        delay = poll_interval
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TaskDeadlineExceeded(task_id)
            try:
                # 单次查询也受剩余预算约束：内部重试和退避不能把等待拖到截止时间之后。
                task = await asyncio.wait_for(self.get_task(task_id), timeout=remaining)
            except asyncio.TimeoutError:
                raise TaskDeadlineExceeded(task_id) from None
            self.last_polls += 1
            if loop.time() >= deadline:
                # 响应虽然返回，但已经超出预算；迟到的终态不能当作有效结果。
                raise TaskDeadlineExceeded(task_id)
            if task["status"]["state"] in TERMINAL_STATES:
                return task
            await asyncio.sleep(min(delay, max(0.0, deadline - loop.time())))
            delay = min(delay * 1.5, 1.0)

    async def artifacts(self, task: dict[str, Any]) -> list[dict[str, Any]]:
        """取出任务全部产物的数据部分。文件 part 会按引用下载，并校验大小与摘要。"""
        results: list[dict[str, Any]] = []
        for artifact in task.get("artifacts", []):
            metadata = artifact.get("metadata") or {}
            for part in artifact.get("parts", []):
                if part.get("kind") == "data":
                    results.append(part["data"])
                elif part.get("kind") == "file":
                    results.append(json.loads(await self.download(part["file"], metadata)))
        return results

    async def download(self, file_part: dict[str, Any], metadata: dict[str, Any] | None = None) -> bytes:
        """下载按引用交付的产物：先核对任务声明的大小，再读取内容并校验 sha256。"""
        uri = file_part.get("uri", "")
        if not uri.startswith(self.base_url):
            raise A2AError(f"产物地址 {uri} 不属于 {self.base_url}", http_status=0)
        declared = metadata or {}
        declared_size = declared.get("size_bytes")
        if type(declared_size) is int and declared_size > self.max_download_bytes:
            # 任务已经声明产物大小，下载前即可拒绝，不必读取超限内容。
            raise ResponseTooLargeError(
                f"产物声明 {declared_size} 字节，超过下载上限 {self.max_download_bytes}",
                http_status=0,
            )
        response = await self._exchange("GET", uri[len(self.base_url):], retry_safe=True)
        if response.status >= 400:
            raise self._error(response)
        header_size = response.headers.get("content-length")
        if header_size and int(header_size) > self.max_download_bytes:
            # 先看声明再决定是否读取：内容很大时可以避免把整个响应体收下来。
            raise ResponseTooLargeError(
                f"产物声明 {header_size} 字节，超过下载上限 {self.max_download_bytes}",
                http_status=response.status,
            )
        if len(response.body) > self.max_download_bytes:
            raise ResponseTooLargeError(f"产物 {len(response.body)} 字节，超过下载上限 {self.max_download_bytes}", http_status=response.status)
        if type(declared_size) is int and len(response.body) != declared_size:
            raise ArtifactIntegrityError(
                f"产物大小为 {len(response.body)} 字节，与任务声明的 {declared_size} 字节不一致",
                http_status=response.status,
            )
        expected_digest = declared.get("sha256") or response.headers.get("x-artifact-sha256")
        if expected_digest and sha256_hex(response.body) != expected_digest:
            raise ArtifactIntegrityError("产物内容与声明的 sha256 不一致", http_status=response.status)
        return response.body

    # ------------------------------------------------------------------ 内部实现
    async def _rpc(
        self,
        method: str,
        params: dict[str, Any],
        *,
        idempotency_key: str | None = None,
        retry_safe: bool,
    ) -> Any:
        body = encode_request(new_id()[:12], method, params)
        response = await self._exchange("POST", "/", body=body, idempotency_key=idempotency_key, retry_safe=retry_safe)
        if response.status >= 400:
            raise self._error(response)
        envelope = decode_response(response.body)
        if envelope.get("error") is not None:
            raise self._error(response)
        return envelope.get("result")

    async def _exchange(
        self,
        method: str,
        path: str,
        *,
        body: bytes = b"",
        idempotency_key: str | None = None,
        retry_safe: bool,
    ) -> HttpResponse:
        """发送请求，并按策略重试。重试只发生在「调用可安全重复」且「错误可能已自行恢复」的情况。"""
        policy = self.retry
        delays = backoff_delays(policy, self.rng)
        self.last_attempts = 0
        while True:
            self.last_attempts += 1
            try:
                response = await self._once(method, path, body, idempotency_key)
            except TransportError:
                # 没有收到任何响应：请求可能已被服务端处理，也可能没有。只有可安全重复的调用才重试。
                if retry_safe and self.last_attempts < policy.max_attempts:
                    await asyncio.sleep(self._delay(next(delays)))
                    continue
                raise
            if len(response.body) > self.max_response_bytes:
                raise ResponseTooLargeError(f"响应 {len(response.body)} 字节，超过客户端上限 {self.max_response_bytes}", http_status=response.status)
            if response.status in policy.retryable_statuses and retry_safe and self.last_attempts < policy.max_attempts:
                await asyncio.sleep(self._delay(next(delays), response.headers.get("retry-after")))
                continue
            return response

    async def _once(self, method: str, path: str, body: bytes, idempotency_key: str | None) -> HttpResponse:
        """发出一次请求。每次请求都分配新的 span id，但 trace id 在整个调用链中保持不变。"""
        span_id = new_span_id()
        self.spans.append(span_id)
        headers = {
            "content-type": "application/json",
            "a2a-version": self.protocol_version,
            "traceparent": format_traceparent(self.trace_id, span_id),
        }
        if self.token:
            headers["authorization"] = f"Bearer {self.token}"
        if idempotency_key:
            headers["idempotency-key"] = idempotency_key
        request = HttpRequest(method, path, headers, body)
        try:
            return await asyncio.wait_for(self.transport.send(self.base_url, request), self.request_timeout)
        except asyncio.TimeoutError as exc:
            # 超时只说明客户端没有等到响应，不代表服务端没有处理这次请求。
            raise RequestTimeout(f"{method} {path} 在 {self.request_timeout} 秒内没有响应") from exc

    def _delay(self, backoff: float, retry_after: str | None = None) -> float:
        """取退避时长与服务端 Retry-After 中较大的一个，但不超过 max_delay。"""
        delay = backoff
        if retry_after:
            try:
                delay = max(delay, min(float(retry_after), self.retry.max_delay))
            except ValueError:
                pass
        return delay

    def _error(self, response: HttpResponse) -> A2AError:
        """把错误响应转成 A2AError，尽量保留 JSON-RPC 错误码、详情与 trace_id。"""
        message = f"HTTP {response.status}"
        code: int | None = None
        data: dict[str, Any] = {}
        trace_id: str | None = None
        try:
            payload = response.json() or {}
        except ValueError:
            payload = {}
        error = payload.get("error")
        if isinstance(error, dict):  # JSON-RPC 错误对象
            code = error.get("code")
            message = error.get("message", message)
            data = error.get("data") or {}
            trace_id = data.get("trace_id")
        elif isinstance(error, str):  # 认证失败等 HTTP 层错误
            message = error
            trace_id = payload.get("trace_id")
        return A2AError(
            message,
            http_status=response.status,
            code=code,
            data=data,
            retryable=response.status in self.retry.retryable_statuses,
            trace_id=trace_id,
        )
