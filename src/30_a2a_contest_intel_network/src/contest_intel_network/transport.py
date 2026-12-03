"""进程内传输层：用请求/响应对象模拟 HTTP，并支持注入连接中断、响应延迟和 5xx 故障。

客户端只依赖 Transport 接口，因此把 InProcessTransport 换成真实 HTTP 客户端时，协议层代码
不需要修改。所有经过的请求都记录在 `exchanges` 中，供测试核对请求头、重试次数和调用顺序。

两种故障的语义不同：
- `drop_next`：请求在送达服务端之前丢失，服务端从未看到这次请求；
- `stall_next`：服务端已经处理完请求，但响应在路上被延迟。客户端超时放弃后，任务其实已经创建。

客户端无法区分这两种情况，所以带副作用的请求在重试时必须携带幂等键。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

Handler = Callable[["HttpRequest"], Awaitable["HttpResponse"]]


class TransportError(Exception):
    """传输层错误：请求没有得到任何 HTTP 响应。响应是否已被服务端处理是未知的。"""


class ConnectionDropped(TransportError):
    """连接在收到响应之前中断。"""


class RequestTimeout(TransportError):
    """客户端等待响应超过了单次请求的超时时间。"""


def normalize_headers(headers: dict[str, str]) -> dict[str, str]:
    """HTTP 头部名称不区分大小写，本实战统一用小写保存和查找。"""
    return {key.lower(): value for key, value in headers.items()}


@dataclass(frozen=True)
class HttpRequest:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes = b""


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""

    def json(self) -> Any:
        return json.loads(self.body) if self.body else None


@dataclass
class Exchange:
    """一次请求/响应的记录。`response` 为 None 表示没有得到响应（连接中断或服务端离线）。"""

    base_url: str
    request: HttpRequest
    started_at: float
    finished_at: float | None = None
    response: HttpResponse | None = None

    @property
    def elapsed(self) -> float:
        """从发出请求到收到响应（或失败）的秒数。"""
        if self.finished_at is None:
            return float("nan")
        return self.finished_at - self.started_at


class Transport:
    """客户端依赖的传输接口。`send` 在收到响应时返回，在连接中断时抛 TransportError。"""

    async def send(self, base_url: str, request: HttpRequest) -> HttpResponse:  # pragma: no cover - 接口声明
        raise NotImplementedError


class InProcessTransport(Transport):
    """把 HTTP 请求直接交给同一事件循环中注册的服务处理，并记录每一次交换。"""

    def __init__(self) -> None:
        self._handlers: dict[str, Handler] = {}
        # 每个队列的元素是 (匹配路径, 故障参数)；匹配路径为 None 表示对该服务的所有请求生效。
        self._drops: dict[str, deque[tuple[str | None, bool]]] = {}
        self._stalls: dict[str, deque[tuple[str | None, float]]] = {}
        self._glitches: dict[str, deque[tuple[str | None, int]]] = {}
        self._down: set[str] = set()
        self._background: set[asyncio.Task[None]] = set()
        self.exchanges: list[Exchange] = []

    # ---- 注册与故障注入。path 为 None 时匹配该服务的所有请求，否则只匹配指定路径。 ----
    def mount(self, base_url: str, handler: Handler) -> None:
        self._handlers[base_url] = handler

    def drop_next(self, base_url: str, times: int = 1, *, path: str | None = None) -> None:
        """让接下来 `times` 次匹配的请求在送达前中断，服务端不会看到这些请求。"""
        self._drops.setdefault(base_url, deque()).extend([(path, True)] * times)

    def stall_next(self, base_url: str, seconds: float, times: int = 1, *, path: str | None = None) -> None:
        """让接下来 `times` 次匹配的请求的响应延迟 `seconds` 秒；服务端处理不受影响。"""
        self._stalls.setdefault(base_url, deque()).extend([(path, seconds)] * times)

    def fail_next(self, base_url: str, status: int, times: int = 1, *, path: str | None = None) -> None:
        """让接下来 `times` 次匹配的请求直接返回指定的 HTTP 状态码，例如 503。"""
        self._glitches.setdefault(base_url, deque()).extend([(path, status)] * times)

    def set_down(self, base_url: str, down: bool = True) -> None:
        """模拟服务整体离线：所有请求都在建立连接时失败。"""
        if down:
            self._down.add(base_url)
        else:
            self._down.discard(base_url)

    def requests(self, base_url: str | None = None, path: str | None = None) -> list[HttpRequest]:
        """按时间顺序返回记录的请求，可按服务地址和路径过滤。"""
        return [
            exchange.request
            for exchange in self.exchanges
            if (base_url is None or exchange.base_url == base_url) and (path is None or exchange.request.path == path)
        ]

    async def wait_idle(self) -> None:
        """等待所有后台交换结束。测试结束前调用，避免事件循环关闭时仍有未完成的任务。"""
        if self._background:
            await asyncio.gather(*list(self._background), return_exceptions=True)

    @staticmethod
    def _take(queue: dict[str, deque[tuple[Any, Any]]], base_url: str, path: str) -> Any:
        """取出队首的故障注入；队首不匹配当前路径时不消费，留给后续请求。"""
        bucket = queue.get(base_url)
        if bucket and bucket[0][0] in (None, path):
            return bucket.popleft()[1]
        return None

    # ---- 传输 ----
    async def send(self, base_url: str, request: HttpRequest) -> HttpResponse:
        exchange = Exchange(base_url, request, started_at=time.monotonic())
        self.exchanges.append(exchange)
        # 服务端处理放在独立任务中：即使调用方放弃等待（客户端超时），请求仍会被服务端处理完。
        # 这与真实 HTTP 一致——客户端超时并不意味着服务端没有收到请求。
        worker = asyncio.create_task(self._exchange(base_url, request, exchange))
        self._background.add(worker)
        worker.add_done_callback(self._consume)
        return await asyncio.shield(worker)

    def _consume(self, task: asyncio.Task[None]) -> None:
        """后台交换结束后的清理：释放引用并取回异常，避免「异常从未被读取」的警告。"""
        self._background.discard(task)
        if not task.cancelled():
            task.exception()

    async def _exchange(self, base_url: str, request: HttpRequest, exchange: Exchange) -> HttpResponse:
        try:
            if base_url in self._down or self._take(self._drops, base_url, request.path):
                raise ConnectionDropped(f"连接 {base_url} 在请求送达前中断")
            handler = self._handlers.get(base_url)
            if handler is None:
                raise ConnectionDropped(f"无法连接 {base_url}：地址未知")
            glitch = self._take(self._glitches, base_url, request.path)
            if glitch:
                response = HttpResponse(
                    glitch,
                    {"content-type": "application/json", "retry-after": "1"},
                    b'{"error":"upstream_unavailable"}',
                )
            else:
                response = await handler(request)
            stall = self._take(self._stalls, base_url, request.path)
            if stall:
                await asyncio.sleep(stall)
            exchange.response = response
            return response
        finally:
            exchange.finished_at = time.monotonic()
