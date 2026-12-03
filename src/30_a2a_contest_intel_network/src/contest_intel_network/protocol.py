"""A2A 线协议的最小模型：Agent Card、Task、Artifact、JSON-RPC 信封、标识符和错误码。

字段名与取值对齐 A2A v1.0 规范：`A2A-Version` 请求头使用 Major.Minor 版本号，Agent Card
发布在 `/.well-known/agent-card.json`，任务状态和错误码沿用规范定义。本模块只保留本实战
用到的部分，并且不包含任何一端的实现，客户端与服务端都只依赖这里。

参考：https://a2a-protocol.org/latest/specification/
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

# ---------------------------------------------------------------------------
# 协议版本与路径
# ---------------------------------------------------------------------------
PROTOCOL_VERSION = "1.0"
SUPPORTED_VERSIONS: tuple[str, ...] = ("1.0",)
AGENT_CARD_PATH = "/.well-known/agent-card.json"
ARTIFACT_PATH_PREFIX = "/artifacts/"

# ---------------------------------------------------------------------------
# JSON-RPC 2.0 方法名
# ---------------------------------------------------------------------------
METHOD_SEND = "message/send"
METHOD_GET = "tasks/get"
METHOD_CANCEL = "tasks/cancel"

# ---------------------------------------------------------------------------
# 任务状态。进入终态后不再变化；两个中断态（input-required / auth-required）尚未结束，仍可取消。
# ---------------------------------------------------------------------------
SUBMITTED = "submitted"
WORKING = "working"
INPUT_REQUIRED = "input-required"
AUTH_REQUIRED = "auth-required"
COMPLETED = "completed"
FAILED = "failed"
CANCELED = "canceled"
REJECTED = "rejected"
TERMINAL_STATES = frozenset({COMPLETED, FAILED, CANCELED, REJECTED})
CANCELABLE_STATES = frozenset({SUBMITTED, WORKING, INPUT_REQUIRED, AUTH_REQUIRED})

# ---------------------------------------------------------------------------
# 错误码。-32700 ~ -32600 是 JSON-RPC 2.0 标准码；-32001 ~ -32099 是 A2A 专属码。
# ---------------------------------------------------------------------------
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
TASK_NOT_FOUND = -32001
TASK_NOT_CANCELABLE = -32002
VERSION_NOT_SUPPORTED = -32009

# ---------------------------------------------------------------------------
# 任务级失败原因，写入 status.error.reason。协议错误表示请求本身不合法，走 JSON-RPC 错误码；
# 任务失败表示请求合法但执行没有成功，走任务状态。两者不要混用：调用方对前者的处理是修正
# 请求，对后者的处理是决定是否换一种方式重试。
# ---------------------------------------------------------------------------
TASK_ERROR_TIMEOUT = "TASK_TIMEOUT"
TASK_ERROR_ARTIFACT_TOO_LARGE = "ARTIFACT_TOO_LARGE"
TASK_ERROR_UNSUPPORTED_SCHEMA = "UNSUPPORTED_SCHEMA_VERSION"
TASK_ERROR_INTERNAL = "INTERNAL"

# 产物大小有两道上限：服务端限制单个任务的内联产物总量，客户端限制单个响应体的大小。
# 两者由不同的一方配置，互不替代。
MAX_ARTIFACT_BYTES = 64 * 1024
MAX_RESPONSE_BYTES = 256 * 1024

# 服务地址、令牌受众和作用域属于部署配置，不属于任何一端的内部实现，所以放在协议模块里。
# 每个服务只要求完成其职责所需的最小作用域。
DISCOVERY_URL = "http://contest-discovery.local"
DISCOVERY_AUDIENCE = "contest-discovery"
DISCOVERY_SCOPE = "contests:read"
PREP_URL = "http://technical-prep.local"
PREP_AUDIENCE = "technical-prep"
PREP_SCOPE = "prep:generate"


# ---------------------------------------------------------------------------
# 标识符
# ---------------------------------------------------------------------------
def new_id() -> str:
    """生成 32 位十六进制的唯一标识，用作任务 ID、上下文 ID、请求 ID 等。"""
    return uuid.uuid4().hex


def new_trace_id() -> str:
    """W3C Trace Context 的 trace-id：32 位十六进制，标识一次完整的跨服务调用。"""
    return uuid.uuid4().hex


def new_span_id() -> str:
    """W3C Trace Context 的 parent-id：16 位十六进制，标识其中一跳。"""
    return uuid.uuid4().bytes[:8].hex()


def format_traceparent(trace_id: str, span_id: str) -> str:
    """生成 `traceparent` 请求头，格式为 版本-轨迹-跨度-采样标志；01 表示本次调用会被记录。"""
    return f"00-{trace_id}-{span_id}-01"


def parse_traceparent(value: str | None) -> tuple[str, str] | None:
    """解析 `traceparent` 请求头，返回 (trace_id, span_id)；格式不符时返回 None。"""
    if not value:
        return None
    parts = value.split("-")
    if len(parts) != 4 or parts[0] != "00":
        return None
    return parts[1], parts[2]


def utc_now() -> str:
    """带时区的 ISO 8601 时间戳。服务端与客户端时区不同时，不带时区的时间会产生歧义。"""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def canonical_json(data: Any) -> str:
    """按键排序、没有多余空白的 JSON。同一份数据只会得到一个字符串，因此可用于计算幂等指纹。"""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


# ---------------------------------------------------------------------------
# Agent Card
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class AgentSkill:
    """Agent Card 中的一项能力。

    `schema_versions` 是本实战的扩展字段，声明该技能接受的输入契约版本；调用方在提交任务时
    必须说明自己使用的版本，服务端据此判断能否处理。
    """

    id: str
    name: str
    description: str
    schema_versions: tuple[str, ...] = ("1",)
    input_modes: tuple[str, ...] = ("application/json",)
    output_modes: tuple[str, ...] = ("application/json",)
    tags: tuple[str, ...] = ()
    examples: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "tags": list(self.tags),
            "examples": list(self.examples),
            "inputModes": list(self.input_modes),
            "outputModes": list(self.output_modes),
            "schemaVersions": list(self.schema_versions),
        }


@dataclass(frozen=True)
class AgentCard:
    """服务对外公布的名片：地址、协议版本、安全方案和技能列表。

    - `version`：服务自身的发布版本（语义化版本），技能或安全方案变化时递增；
    - `protocol_version` / `supported_versions`：服务实现的 A2A 协议版本；
    - `security_schemes` / `security`：沿用 OpenAPI 的写法，声明调用方需要提供的凭证。
    """

    name: str
    description: str
    url: str
    version: str
    skills: tuple[AgentSkill, ...] = ()
    protocol_version: str = PROTOCOL_VERSION
    supported_versions: tuple[str, ...] = SUPPORTED_VERSIONS
    security_schemes: dict[str, dict[str, str]] = field(
        default_factory=lambda: {"bearerAuth": {"type": "http", "scheme": "bearer"}}
    )
    security: tuple[dict[str, list[str]], ...] = field(default_factory=lambda: ({"bearerAuth": []},))

    def skill(self, skill_id: str) -> AgentSkill | None:
        for skill in self.skills:
            if skill.id == skill_id:
                return skill
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "agentCard",
            "name": self.name,
            "description": self.description,
            "url": self.url,
            "version": self.version,
            "protocolVersion": self.protocol_version,
            "supportedProtocolVersions": list(self.supported_versions),
            "capabilities": {"streaming": False, "pushNotifications": False},
            "defaultInputModes": ["application/json"],
            "defaultOutputModes": ["application/json"],
            "skills": [skill.to_dict() for skill in self.skills],
            "securitySchemes": self.security_schemes,
            "security": [dict(item) for item in self.security],
        }


# ---------------------------------------------------------------------------
# Task 与 Artifact
# ---------------------------------------------------------------------------
@dataclass
class TaskStatus:
    """任务状态。`error` 只在 failed / rejected 时出现，含 reason（机器可读）、message 和 data。"""

    state: str
    timestamp: str = field(default_factory=utc_now)
    error: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"state": self.state, "timestamp": self.timestamp}
        if self.error is not None:
            payload["error"] = self.error
        return payload


def _part_size_bytes(part: dict[str, Any]) -> int:
    """单个 part 的字节数。引用型 part 只计算引用本身，被引用的内容在下载时单独计量。"""
    return len(canonical_json(part).encode())


@dataclass
class Artifact:
    """任务产物。`parts` 是 A2A 的 Part 列表，本实战用到两种：

    - 数据 part：`{"kind": "data", "data": {...}}`，内容内联在任务里；
    - 文件 part：`{"kind": "file", "file": {"uri": ..., "mimeType": ...}}`，只含引用，内容另行下载。
    """

    artifact_id: str
    name: str
    parts: list[dict[str, Any]]
    metadata: dict[str, Any] = field(default_factory=dict)

    def size_bytes(self) -> int:
        """产物的内联大小：按规范化 JSON 的 UTF-8 字节数计算，与服务端实际发送的字节数一致。"""
        return sum(_part_size_bytes(part) for part in self.parts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "artifact",
            "artifactId": self.artifact_id,
            "name": self.name,
            "parts": self.parts,
            "metadata": self.metadata,
        }


@dataclass
class Task:
    """一次调用的服务端记录。`id` 由服务端生成；`context_id` 把同一业务过程中的多个任务归为一组。"""

    id: str
    context_id: str
    status: TaskStatus
    artifacts: list[Artifact] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def state(self) -> str:
        return self.status.state

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "task",
            "id": self.id,
            "contextId": self.context_id,
            "status": self.status.to_dict(),
            "artifacts": [artifact.to_dict() for artifact in self.artifacts],
            "metadata": dict(self.metadata),
        }


def data_artifact(name: str, data: dict[str, Any]) -> Artifact:
    """构造内联数据产物，并记录内容的大小与摘要，供调用方校验完整性。"""
    encoded = canonical_json(data).encode()
    return Artifact(
        artifact_id=new_id(),
        name=name,
        parts=[{"kind": "data", "data": data}],
        metadata={"size_bytes": len(encoded), "sha256": sha256_hex(encoded)},
    )


# ---------------------------------------------------------------------------
# Message 与 JSON-RPC 信封
# ---------------------------------------------------------------------------
def build_message(skill_id: str, data: dict[str, Any], schema_version: str = "1") -> dict[str, Any]:
    """构造客户端发给服务端的 Message。

    A2A 规范不规定如何在消息中指定技能。本实战约定：`metadata` 显式声明技能与契约版本，
    第一个 `data` part 携带结构化输入。服务端用 `parse_message` 按同一约定解析。
    """
    return {
        "role": "user",
        "kind": "message",
        "messageId": new_id(),
        "parts": [{"kind": "data", "data": data}],
        "metadata": {"skill_id": skill_id, "schema_version": schema_version},
    }


def parse_message(message: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    """解析 Message，返回 (skill_id, schema_version, data)。格式不符时抛 ValueError。"""
    metadata = message.get("metadata") or {}
    skill_id = metadata.get("skill_id")
    schema_version = metadata.get("schema_version")
    if not isinstance(skill_id, str) or not skill_id:
        raise ValueError("message.metadata.skill_id 必须是非空字符串")
    if not isinstance(schema_version, str) or not schema_version:
        raise ValueError("message.metadata.schema_version 必须是非空字符串")
    for part in message.get("parts") or []:
        if isinstance(part, dict) and part.get("kind") == "data" and isinstance(part.get("data"), dict):
            return skill_id, schema_version, part["data"]
    raise ValueError("message.parts 必须包含一个 kind=data 的 part")


def encode_request(request_id: str, method: str, params: dict[str, Any]) -> bytes:
    """JSON-RPC 2.0 请求。`request_id` 只用于把这一次响应和请求对上，与任务 ID 无关。"""
    return canonical_json({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}).encode()


def decode_response(body: bytes) -> dict[str, Any]:
    """解析 JSON-RPC 2.0 响应。响应中含 `error` 表示这次调用失败。"""
    envelope = json.loads(body) if body else {}
    if envelope.get("jsonrpc") != "2.0":
        raise ValueError("响应不是 JSON-RPC 2.0")
    return envelope
