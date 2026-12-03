"""A2A 服务端基类：集中处理协议细节，业务 Agent 只需声明技能并实现 run()。

每个请求按固定顺序经过四道关卡，顺序本身是一条设计决策：
版本协商 → 路由 → 认证 → JSON-RPC 分发。版本不符的客户端不进入业务逻辑；未认证的请求
除了读取公开的 Agent Card 之外什么都做不了。

任务的生命周期、幂等、取消竞态、产物大小校验和链路日志都在这里实现，子类不接触这些细节。
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from .auth import AUTH_INSUFFICIENT_SCOPE, AUTH_MISSING, Claims, verify_token
from .protocol import (
    AGENT_CARD_PATH,
    ARTIFACT_PATH_PREFIX,
    CANCELED,
    CANCELABLE_STATES,
    COMPLETED,
    FAILED,
    INVALID_PARAMS,
    INVALID_REQUEST,
    MAX_ARTIFACT_BYTES,
    METHOD_CANCEL,
    METHOD_GET,
    METHOD_NOT_FOUND,
    METHOD_SEND,
    PARSE_ERROR,
    REJECTED,
    SUBMITTED,
    SUPPORTED_VERSIONS,
    TASK_ERROR_ARTIFACT_TOO_LARGE,
    TASK_ERROR_INTERNAL,
    TASK_ERROR_TIMEOUT,
    TASK_ERROR_UNSUPPORTED_SCHEMA,
    TASK_NOT_CANCELABLE,
    TASK_NOT_FOUND,
    VERSION_NOT_SUPPORTED,
    WORKING,
    AgentCard,
    AgentSkill,
    Artifact,
    Task,
    TaskStatus,
    canonical_json,
    format_traceparent,
    new_id,
    new_span_id,
    parse_message,
    parse_traceparent,
    sha256_hex,
    utc_now,
)
from .transport import HttpResponse

# 输入不符合契约时业务代码抛出 ValueError。它的消息可以直接返回给调用方；其他异常视为内部错误。
TASK_ERROR_BAD_INPUT = "BAD_INPUT"


class RpcError(Exception):
    """处理函数抛出的 JSON-RPC 错误，由 handle() 统一转成响应。"""

    def __init__(self, http_status: int, code: int, message: str, data: dict[str, Any] | None = None):
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.message = message
        self.data = data or {}


def json_response(status: int, payload: Any, headers: dict[str, str] | None = None) -> HttpResponse:
    """序列化 JSON 并补充 Content-Type 与 Content-Length，与真实 HTTP 响应保持一致。"""
    body = canonical_json(payload).encode()
    response_headers = dict(headers or {})
    response_headers.setdefault("content-type", "application/json")
    response_headers["content-length"] = str(len(body))
    return HttpResponse(status, response_headers, body)


class A2AService:
    """实现 A2A 协议的服务端基类。

    子类在构造时声明技能、受众和作用域，并实现 `run(task, data)`：接收结构化输入，返回产物列表。
    """

    def __init__(
        self,
        *,
        name: str,
        description: str,
        url: str,
        audience: str,
        required_scopes: frozenset[str],
        skills: tuple[AgentSkill, ...],
        secret: bytes,
        version: str = "1.0.0",
        supported_versions: tuple[str, ...] = SUPPORTED_VERSIONS,
        task_timeout: float = 10.0,
        max_artifact_bytes: int = MAX_ARTIFACT_BYTES,
        card_max_age: int = 300,
    ) -> None:
        self.card = AgentCard(
            name=name,
            description=description,
            url=url,
            version=version,
            skills=skills,
            supported_versions=supported_versions,
        )
        self.audience = audience
        self.required_scopes = frozenset(required_scopes)
        self.secret = secret
        self.task_timeout = task_timeout
        self.max_artifact_bytes = max_artifact_bytes
        self.card_max_age = card_max_age

        self.tasks: dict[str, Task] = {}
        self.events: list[dict[str, Any]] = []  # 结构化日志，每条都带 trace_id
        self._workers: dict[str, asyncio.Task[None]] = {}
        # 幂等键 → (请求指纹, 任务 ID)。本例保存在进程内存中；生产环境需要持久化并设置保留窗口。
        self._idempotency: dict[str, tuple[str, str]] = {}
        self._blobs: dict[str, tuple[bytes, str]] = {}
        # 保护任务状态迁移。完成与取消可能同时到达，只允许先到的一方生效。asyncio 是单线程的，
        # 但「检查状态」与「写入状态」之间如果出现 await 就可能被打断，用锁把这一段变成原子操作。
        self._lock = asyncio.Lock()

    async def run(self, task: Task, data: dict[str, Any]) -> list[Artifact]:
        """业务逻辑：返回产物列表。抛出 ValueError 表示输入不符合契约，其他异常按内部错误处理。"""
        raise NotImplementedError

    # ------------------------------------------------------------------ 入口
    async def handle(self, request) -> HttpResponse:
        """处理一次 HTTP 请求。四道关卡的顺序见模块说明。"""
        trace_id, span_id = parse_traceparent(request.headers.get("traceparent")) or (new_id(), new_span_id())
        trace = {"trace_id": trace_id, "span_id": span_id}

        # 第一道：Agent Card 公开可读，不需要认证，也不要求协议版本——调用方要先读到卡片才能协商版本。
        if request.method == "GET" and request.path == AGENT_CARD_PATH:
            return self._card(trace_id, span_id)

        # 第二道：版本协商。除卡片之外的请求都必须声明客户端使用的协议版本。
        version = request.headers.get("a2a-version")
        if version not in self.card.supported_versions:
            return self._error(
                400,
                None,
                VERSION_NOT_SUPPORTED,
                f"A2A-Version {version!r} 不受支持",
                {"supported": list(self.card.supported_versions)},
                trace_id,
                span_id,
                version,
            )

        # 第三道：路由与认证。
        claims, failure = self._authenticate(request)
        if request.method == "GET" and request.path.startswith(ARTIFACT_PATH_PREFIX):
            if claims is None:
                return self._auth_failure(failure, trace_id, span_id, version)
            return self._artifact(request.path, trace_id, span_id, version)
        if request.method != "POST" or request.path != "/":
            return self._error(404, None, METHOD_NOT_FOUND, "未知路径", {}, trace_id, span_id, version)
        if claims is None:
            return self._auth_failure(failure, trace_id, span_id, version)

        # 第四道：解析 JSON-RPC 并分发。
        try:
            envelope = json.loads(request.body or b"")
        except ValueError:
            return self._error(400, None, PARSE_ERROR, "请求体不是合法的 JSON", {}, trace_id, span_id, version)
        request_id = envelope.get("id") if isinstance(envelope, dict) else None
        if not isinstance(envelope, dict) or envelope.get("jsonrpc") != "2.0":
            return self._error(400, request_id, INVALID_REQUEST, "不是 JSON-RPC 2.0 请求", {}, trace_id, span_id, version)
        method = envelope.get("method")
        params = envelope.get("params") or {}
        if not isinstance(params, dict):
            return self._error(400, request_id, INVALID_REQUEST, "params 必须是对象", {}, trace_id, span_id, version)
        handlers = {METHOD_SEND: self._send, METHOD_GET: self._get, METHOD_CANCEL: self._cancel}
        handler = handlers.get(method) if isinstance(method, str) else None
        if handler is None:
            return self._error(404, request_id, METHOD_NOT_FOUND, f"未知方法 {method!r}", {}, trace_id, span_id, version)

        try:
            result = await handler(params, request.headers, claims, trace)
        except RpcError as exc:
            self._log("rpc.rejected", trace, code=exc.code, message=exc.message)
            return self._error(exc.http_status, request_id, exc.code, exc.message, exc.data, trace_id, span_id, version)
        self._log("rpc.completed", trace, method=method)
        return json_response(200, {"jsonrpc": "2.0", "id": request_id, "result": result}, self._headers(trace_id, span_id, version))

    # ------------------------------------------------------------- 三个 RPC 方法
    async def _send(self, params: dict[str, Any], headers: dict[str, str], claims: Claims, trace: dict[str, str]) -> dict[str, Any]:
        """message/send：校验请求 → 查幂等记录 → 创建任务 → 启动后台处理，立即返回 working 状态的任务。"""
        message = params.get("message")
        if not isinstance(message, dict):
            raise RpcError(400, INVALID_PARAMS, "params.message 必须是对象")
        try:
            skill_id, schema_version, data = parse_message(message)
        except ValueError as exc:
            raise RpcError(400, INVALID_PARAMS, str(exc)) from exc
        skill = self.card.skill(skill_id)
        if skill is None:
            raise RpcError(400, INVALID_PARAMS, f"技能 {skill_id!r} 不存在", {"reason": "UNKNOWN_SKILL"})
        context_id = params.get("contextId")
        if context_id is not None and not isinstance(context_id, str):
            raise RpcError(400, INVALID_PARAMS, "params.contextId 必须是字符串")

        # 指纹必须按请求里的原始 contextId 计算：省略 contextId 时，客户端重试仍会发送 null，
        # 不能先用新生成的 ID 计算指纹，否则同一幂等键的第二次请求会被误判为冲突。
        key = headers.get("idempotency-key")
        fingerprint = sha256_hex(canonical_json([skill_id, schema_version, data, context_id]).encode())
        if key:
            recorded = self._idempotency.get(key)
            if recorded is not None:
                recorded_fingerprint, task_id = recorded
                if recorded_fingerprint != fingerprint:
                    raise RpcError(400, INVALID_PARAMS, "同一幂等键不能用于不同的请求", {"reason": "IDEMPOTENCY_CONFLICT"})
                self._log("task.replayed", trace, task_id=task_id)
                return self.tasks[task_id].to_dict()

        # 只有首次创建任务时才生成上下文 ID，后续重试会按已记录的 contextId 返回原任务。
        context_id = context_id or new_id()

        task = Task(
            id=new_id(),
            context_id=context_id,
            status=TaskStatus(SUBMITTED),
            metadata={
                "trace_id": trace["trace_id"],
                "span_id": trace["span_id"],
                "skill_id": skill_id,
                "schema_version": schema_version,
                "requested_by": claims.subject,
                "idempotency_key_sha256": sha256_hex(key.encode()) if key else None,
            },
        )
        self.tasks[task.id] = task
        if key:
            self._idempotency[key] = (fingerprint, task.id)

        if schema_version not in skill.schema_versions:
            # 契约版本不符是服务端的决定，不是请求格式错误：同步返回 rejected 终态任务，不启动处理。
            task.status = TaskStatus(
                REJECTED,
                error={
                    "reason": TASK_ERROR_UNSUPPORTED_SCHEMA,
                    "message": f"技能 {skill_id} 支持的契约版本为 {list(skill.schema_versions)}，收到 {schema_version!r}",
                    "data": {"supported": list(skill.schema_versions)},
                },
            )
            self._log("task.rejected", trace, task_id=task.id)
            return task.to_dict()

        task.status = TaskStatus(WORKING)
        self._workers[task.id] = asyncio.create_task(self._run(task, data, trace))
        self._log("task.accepted", trace, task_id=task.id)
        return task.to_dict()

    async def _get(self, params: dict[str, Any], headers: dict[str, str], claims: Claims, trace: dict[str, str]) -> dict[str, Any]:
        """tasks/get：返回任务快照。任务不存在时返回 404 + TaskNotFoundError。"""
        task = self.tasks.get(str(params.get("id", "")))
        if task is None:
            raise RpcError(404, TASK_NOT_FOUND, "任务不存在或已清理")
        return task.to_dict()

    async def _cancel(self, params: dict[str, Any], headers: dict[str, str], claims: Claims, trace: dict[str, str]) -> dict[str, Any]:
        """tasks/cancel：可取消状态下迁移为 canceled 并停止后台处理；重复取消是幂等的。"""
        task_id = str(params.get("id", ""))
        task = self.tasks.get(task_id)
        if task is None:
            raise RpcError(404, TASK_NOT_FOUND, "任务不存在或已清理")
        async with self._lock:
            if task.state == CANCELED:
                return task.to_dict()
            if task.state not in CANCELABLE_STATES:
                raise RpcError(400, TASK_NOT_CANCELABLE, f"任务处于 {task.state}，不能取消")
            task.status = TaskStatus(CANCELED)
        worker = self._workers.get(task_id)
        if worker is not None:
            worker.cancel()
        self._log("task.canceled", trace, task_id=task_id)
        return task.to_dict()

    # ------------------------------------------------------------- 后台处理
    async def _run(self, task: Task, data: dict[str, Any], trace: dict[str, str]) -> None:
        """执行业务逻辑并把结果写入任务。任何失败都转化为任务终态，不会让任务永远停在 working。"""
        try:
            artifacts = await asyncio.wait_for(self.run(task, data), timeout=self.task_timeout)
        except asyncio.CancelledError:
            # 取消由 _cancel 发起，状态已经迁移；这里只负责停下并记录日志。
            self._log("task.worker_stopped", trace, task_id=task.id)
            return
        except asyncio.TimeoutError:
            await self._fail(task, trace, TASK_ERROR_TIMEOUT, f"处理超过 {self.task_timeout} 秒")
            return
        except ValueError as exc:
            await self._fail(task, trace, TASK_ERROR_BAD_INPUT, str(exc))
            return
        except Exception as exc:  # 内部错误：不向调用方暴露细节，只返回异常类型名
            await self._fail(task, trace, TASK_ERROR_INTERNAL, "服务内部错误", {"exception": type(exc).__name__})
            return

        total = sum(artifact.size_bytes() for artifact in artifacts)
        if total > self.max_artifact_bytes:
            await self._fail(
                task,
                trace,
                TASK_ERROR_ARTIFACT_TOO_LARGE,
                "产物超过内联大小上限，请改为按引用交付",
                {"limit_bytes": self.max_artifact_bytes, "actual_bytes": total},
            )
            return

        async with self._lock:
            if task.state != WORKING:
                # 等待结果期间任务已被取消，迟到的结果作废。
                self._log("task.result_discarded", trace, task_id=task.id)
                return
            task.artifacts = list(artifacts)
            task.status = TaskStatus(COMPLETED)
        self._log("task.completed", trace, task_id=task.id, artifact_bytes=total)

    async def _fail(self, task: Task, trace: dict[str, str], reason: str, message: str, data: dict[str, Any] | None = None) -> None:
        """把仍在 working 的任务标记为 failed。已进入其他终态（例如被取消）的任务保持原状。"""
        async with self._lock:
            if task.state != WORKING:
                return
            task.status = TaskStatus(FAILED, error={"reason": reason, "message": message, "data": data or {}})
        self._log("task.failed", trace, task_id=task.id, reason=reason)

    def reference_artifact(self, name: str, payload: dict[str, Any]) -> Artifact:
        """把大产物存入 Blob 区，返回只含 URI 引用的产物。引用本身很小，内容在下载时单独限制大小。"""
        encoded = canonical_json(payload).encode()
        artifact_id = new_id()
        digest = sha256_hex(encoded)
        self._blobs[artifact_id] = (encoded, digest)
        return Artifact(
            artifact_id=artifact_id,
            name=name,
            parts=[{"kind": "file", "file": {"uri": f"{self.card.url}{ARTIFACT_PATH_PREFIX}{artifact_id}", "mimeType": "application/json"}}],
            metadata={"size_bytes": len(encoded), "sha256": digest},
        )

    # ------------------------------------------------------------- 认证、卡片、产物下载
    def _authenticate(self, request) -> tuple[Claims | None, str | None]:
        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token:
            return None, AUTH_MISSING
        return verify_token(
            token,
            self.secret,
            audience=self.audience,
            required_scopes=self.required_scopes,
            now=time.time(),
        )

    def _auth_failure(self, reason: str, trace_id: str, span_id: str, version: str | None) -> HttpResponse:
        """401 表示身份未被接受（缺失、无效、过期或受众不符）；403 表示身份有效但权限不足。"""
        headers = self._headers(trace_id, span_id, version)
        if reason == AUTH_INSUFFICIENT_SCOPE:
            return json_response(
                403,
                {"error": reason, "required_scopes": sorted(self.required_scopes), "trace_id": trace_id},
                headers,
            )
        headers["www-authenticate"] = f'Bearer realm="{self.audience}", error="{reason}"'
        return json_response(401, {"error": reason, "trace_id": trace_id}, headers)

    def _card(self, trace_id: str, span_id: str) -> HttpResponse:
        headers = self._headers(trace_id, span_id)
        # 卡片很少变化：用 version 派生 ETag，并声明缓存时间，调用方可用条件请求避免重复下载。
        headers["etag"] = f'"card-{self.card.version}"'
        headers["cache-control"] = f"max-age={self.card_max_age}"
        return json_response(200, self.card.to_dict(), headers)

    def _artifact(self, path: str, trace_id: str, span_id: str, version: str) -> HttpResponse:
        blob = self._blobs.get(path[len(ARTIFACT_PATH_PREFIX):])
        if blob is None:
            return json_response(404, {"error": "artifact_not_found", "trace_id": trace_id}, self._headers(trace_id, span_id, version))
        encoded, digest = blob
        headers = self._headers(trace_id, span_id, version)
        headers["content-type"] = "application/json"
        # 声明大小和摘要，调用方可以在读取内容之前判断是否过大，读取之后校验完整性。
        headers["content-length"] = str(len(encoded))
        headers["x-artifact-sha256"] = digest
        return HttpResponse(200, headers, encoded)

    def _error(self, http_status: int, request_id: Any, code: int, message: str, data: dict[str, Any], trace_id: str, span_id: str, version: str | None) -> HttpResponse:
        """JSON-RPC 错误响应。错误详情中附带 trace_id，调用方报障时可以直接给出检索键。"""
        payload = {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message, "data": {**data, "trace_id": trace_id}}}
        return json_response(http_status, payload, self._headers(trace_id, span_id, version))

    def _headers(self, trace_id: str, span_id: str, version: str | None = None) -> dict[str, str]:
        """每个响应都回显本次请求的协议版本和 traceparent，调用方据此核对服务端实际使用的版本。"""
        return {
            "a2a-version": version or self.card.protocol_version,
            "traceparent": format_traceparent(trace_id, span_id),
        }

    def _log(self, event: str, trace: dict[str, str], **fields: Any) -> None:
        """写一条结构化日志。每条都带 trace_id，不同服务的日志可以据此串成同一条链路。"""
        self.events.append({"service": self.card.name, "event": event, "timestamp": utc_now(), **trace, **fields})
