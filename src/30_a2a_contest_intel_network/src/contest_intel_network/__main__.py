"""运行示例：正常协作、等待超时后取消、连接中断自动重试、产物过大、按引用交付。

每个场景都输出同一份结构化报告。重点观察 steps 中的 attempts（提交时的请求数）、polls
（轮询状态的次数）、state（任务终态）和 error（失败原因），以及贯穿全程的 trace_id。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from typing import Any

from .auth import Claims, issue_token
from .client import RetryPolicy
from .contest_discovery import ContestDiscoveryService
from .coordinator import Coordinator
from .protocol import DISCOVERY_AUDIENCE, DISCOVERY_SCOPE, PREP_AUDIENCE, PREP_SCOPE
from .technical_prep import TechnicalPrepService
from .transport import InProcessTransport

SECRET = b"lab-secret-for-hmac-signing"

SCENARIOS: dict[str, str] = {
    "normal": "正常协作：发现比赛 → 生成备赛计划",
    "timeout": "等待超时：B 处理太慢，Coordinator 在预算用完时取消任务",
    "retry": "连接中断：提交请求在途中丢失，客户端携带幂等键自动重试",
    "oversized": "产物过大：C 的内联产物超过上限，任务失败，报告降级为 partial",
    "reference": "按引用交付：同样的产物改为 URI 引用，下载后校验摘要",
}


def issue_tokens(secret: bytes = SECRET, ttl: float = 3600.0) -> dict[str, str]:
    """为 Coordinator 签发面向两个服务的令牌。每个令牌只包含对应服务的最小作用域。"""
    now = time.time()
    return {
        DISCOVERY_AUDIENCE: issue_token(Claims("coordinator", DISCOVERY_AUDIENCE, {DISCOVERY_SCOPE}, now + ttl), secret),
        PREP_AUDIENCE: issue_token(Claims("coordinator", PREP_AUDIENCE, {PREP_SCOPE}, now + ttl), secret),
    }


def build_network(scenario: str) -> tuple[InProcessTransport, ContestDiscoveryService, TechnicalPrepService]:
    """按场景装配服务并注册到传输层。Coordinator 只拿到传输层和令牌，不接触服务对象。"""
    transport = InProcessTransport()
    discovery = ContestDiscoveryService(secret=SECRET, work_duration=2.0 if scenario == "timeout" else 0.3)
    prep = TechnicalPrepService(
        secret=SECRET,
        verbosity=20 if scenario in ("oversized", "reference") else 0,
        artifact_mode="reference" if scenario == "reference" else "inline",
    )
    transport.mount(discovery.card.url, discovery.handle)
    transport.mount(prep.card.url, prep.handle)
    if scenario == "retry":
        transport.drop_next(discovery.card.url, times=1, path="/")  # 只丢提交请求，卡片读取不受影响
    return transport, discovery, prep


def run_scenario(scenario: str) -> dict[str, Any]:
    transport, discovery, prep = build_network(scenario)
    coordinator = Coordinator(
        transport,
        tokens=issue_tokens(),
        budget=0.6 if scenario == "timeout" else 10.0,
        retry=RetryPolicy(max_attempts=3, base_delay=0.05, max_delay=0.2),
    )
    report = asyncio.run(coordinator.run({"topic": "python", "within_days": 90, "weeks": 4}))
    payload = report.to_dict()
    payload["scenario"] = scenario
    payload["tasks_created"] = {"contest-discovery": len(discovery.tasks), "technical-prep": len(prep.tasks)}
    payload["worker_cancelled"] = discovery.interrupted
    payload["exchanges"] = len(transport.exchanges)
    return payload


def print_summary(payload: dict[str, Any]) -> None:
    print(f"\n=== {payload['scenario']}：{SCENARIOS[payload['scenario']]} ===")
    print(f"trace_id   {payload['trace_id']}")
    print(f"状态       {payload['status']}" + (f"（{payload['error']}）" if payload["error"] else ""))
    for step in payload["steps"]:
        print(
            f"步骤       {step['service']:<16} {step['skill_id']:<18} 卡片 {step['card_version']} "
            f"task {str(step['task_id'])[:8]} 状态 {step['state']} 请求 {step['attempts']} 次 轮询 {step['polls']} 次 "
            f"耗时 {step['elapsed_ms']} ms"
            + (f" 错误 {step['error']}" if step["error"] else "")
        )
    contests = payload.get("contests") or []
    print(f"比赛       {len(contests)} 场" + (f"，首选 {contests[0]['name']}（报名截止 {contests[0]['registration_deadline']}）" if contests else ""))
    plan = payload.get("prep_plan")
    if plan:
        print(f"备赛计划   {len(plan['weeks'])} 周，共 {plan['total_hours']} 学时")
    print(f"服务端任务 {payload['tasks_created']}，交换 {payload['exchanges']} 次，B 被取消 {payload['worker_cancelled']} 次")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="协会比赛情报 Agent 网络示例")
    parser.add_argument("--scenario", choices=[*SCENARIOS, "all"], default="all", help="要运行的场景，默认全部")
    parser.add_argument("--json", action="store_true", help="输出完整的 JSON 报告")
    args = parser.parse_args(argv)
    names = list(SCENARIOS) if args.scenario == "all" else [args.scenario]
    for name in names:
        payload = run_scenario(name)
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print_summary(payload)


if __name__ == "__main__":
    main()
