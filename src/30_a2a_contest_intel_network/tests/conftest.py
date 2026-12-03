"""测试共用装配：传输层、两个服务和令牌签发。"""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import pytest

from contest_intel_network.contest_discovery import ContestDiscoveryService
from contest_intel_network.technical_prep import TechnicalPrepService
from contest_intel_network.transport import InProcessTransport
from contest_intel_network.auth import Claims, issue_token
from contest_intel_network.protocol import (
    DISCOVERY_AUDIENCE,
    DISCOVERY_SCOPE,
    PREP_AUDIENCE,
    PREP_SCOPE,
)

SECRET = b"test-secret-for-hmac"


def make_token(audience: str, scopes: set[str] | None = None, *, ttl: float = 3600.0, subject: str = "coordinator") -> str:
    """签发测试用令牌。`scopes` 为 None 时使用该服务的最小作用域。"""
    if scopes is None:
        scopes = {DISCOVERY_SCOPE} if audience == DISCOVERY_AUDIENCE else {PREP_SCOPE}
    now = time.time()
    return issue_token(Claims(subject, audience, frozenset(scopes), now + ttl), SECRET)


def make_tokens(**overrides: Any) -> dict[str, str]:
    """Coordinator 使用的令牌表：每个服务一枚，只含最小作用域。"""
    return {DISCOVERY_AUDIENCE: make_token(DISCOVERY_AUDIENCE), PREP_AUDIENCE: make_token(PREP_AUDIENCE), **overrides}


class Lab(SimpleNamespace):
    """一次测试使用的网络：transport、两个服务和令牌。服务参数可在测试中覆盖。"""

    transport: InProcessTransport
    discovery: ContestDiscoveryService
    prep: TechnicalPrepService


def build_lab(**service_kwargs: Any) -> Lab:
    """装配网络。`service_kwargs` 中以 discovery_/prep_ 开头的参数传给对应服务。"""
    discovery_kwargs = {key[len("discovery_"):]: value for key, value in service_kwargs.items() if key.startswith("discovery_")}
    prep_kwargs = {key[len("prep_"):]: value for key, value in service_kwargs.items() if key.startswith("prep_")}
    discovery_kwargs.setdefault("work_duration", 0.05)
    prep_kwargs.setdefault("work_duration", 0.05)
    transport = InProcessTransport()
    discovery = ContestDiscoveryService(secret=SECRET, **discovery_kwargs)
    prep = TechnicalPrepService(secret=SECRET, **prep_kwargs)
    transport.mount(discovery.card.url, discovery.handle)
    transport.mount(prep.card.url, prep.handle)
    return Lab(transport=transport, discovery=discovery, prep=prep, tokens=make_tokens())


@pytest.fixture
def lab() -> Lab:
    return build_lab()
