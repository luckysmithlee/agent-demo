"""最小 Bearer 令牌：HMAC-SHA256 签名，携带受众、作用域和过期时间。

真实部署通常使用 Agent Card 中 `securitySchemes` 声明的 OAuth2 / OIDC 等方案。这里用自签
令牌演示三条与具体方案无关的规则：

1. 受众（audience）：令牌只对签发时指定的服务有效，防止把发给 B 的令牌拿去调用 C；
2. 作用域（scope）：令牌只授予完成职责所需的最小权限；
3. 过期时间（expires_at）：泄露的令牌只在有限时间内可用。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Any

from .protocol import canonical_json

# 认证失败原因。前四种表示身份未被服务接受（HTTP 401），最后一种表示身份有效但权限不足（HTTP 403）。
AUTH_MISSING = "missing"
AUTH_INVALID = "invalid_token"
AUTH_EXPIRED = "expired"
AUTH_WRONG_AUDIENCE = "wrong_audience"
AUTH_INSUFFICIENT_SCOPE = "insufficient_scope"


@dataclass(frozen=True)
class Claims:
    """令牌中声明的内容。`scopes` 用 frozenset 保存，比较时与顺序无关。"""

    subject: str
    audience: str
    scopes: frozenset[str]
    expires_at: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "sub": self.subject,
            "aud": self.audience,
            "scopes": sorted(self.scopes),
            "exp": self.expires_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Claims":
        scopes = data["scopes"]
        if not isinstance(scopes, list) or not all(isinstance(item, str) for item in scopes):
            raise ValueError("scopes 必须是字符串数组")
        return cls(
            subject=str(data["sub"]),
            audience=str(data["aud"]),
            scopes=frozenset(scopes),
            expires_at=float(data["exp"]),
        )


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def issue_token(claims: Claims, secret: bytes) -> str:
    """签发 `payload.signature` 形式的令牌。签名覆盖整个 payload，任何字段被改动都会导致验签失败。"""
    payload = _b64url(canonical_json(claims.to_dict()).encode())
    signature = hmac.new(secret, payload.encode(), hashlib.sha256).digest()
    return f"{payload}.{_b64url(signature)}"


def verify_token(
    token: str,
    secret: bytes,
    *,
    audience: str,
    required_scopes: frozenset[str] = frozenset(),
    now: float,
) -> tuple[Claims | None, str | None]:
    """验证令牌，返回 (claims, None) 表示通过，返回 (None, 失败原因) 表示拒绝。

    校验顺序：签名 → 结构 → 过期 → 受众 → 作用域。先验证签名再读取字段，因为未被签名的
    字段不可信；过期检查放在受众和作用域之前，避免用一枚已过期的令牌探测服务的权限配置。
    """
    payload, _, signature = token.partition(".")
    if not signature:
        return None, AUTH_INVALID
    expected = hmac.new(secret, payload.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(signature.encode(), _b64url(expected).encode()):
        return None, AUTH_INVALID
    try:
        padded = payload + "=" * (-len(payload) % 4)
        claims = Claims.from_dict(json.loads(base64.urlsafe_b64decode(padded)))
    except (ValueError, KeyError, TypeError):
        return None, AUTH_INVALID
    if claims.expires_at <= now:
        return None, AUTH_EXPIRED
    if claims.audience != audience:
        return None, AUTH_WRONG_AUDIENCE
    if not required_scopes <= claims.scopes:
        return None, AUTH_INSUFFICIENT_SCOPE
    return claims, None
