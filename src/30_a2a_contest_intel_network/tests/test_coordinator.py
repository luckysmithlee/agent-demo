"""Coordinator 的完整流程：发现能力 → 提交任务 → 接收状态 → 接收产物，以及失败时的降级。"""

from __future__ import annotations

import asyncio
import json

from contest_intel_network.coordinator import Coordinator
from contest_intel_network.protocol import DISCOVERY_URL, PREP_URL

REQUEST = {"topic": "python", "within_days": 90, "weeks": 4}


def run(lab, **coordinator_kwargs):
    async def main():
        report = await Coordinator(lab.transport, tokens=lab.tokens, poll_interval=0.02, **coordinator_kwargs).run(REQUEST)
        await lab.transport.wait_idle()
        return report

    return asyncio.run(main())


def test_full_flow_follows_discover_submit_status_artifact(lab):
    report = run(lab)

    assert report.status == "ok", report.error
    sequence = [(exchange.base_url, exchange.request.method, exchange.request.path) for exchange in lab.transport.exchanges]
    card = ("/.well-known/agent-card.json",)
    assert sequence[0] == (DISCOVERY_URL, "GET", *card)
    assert sequence[1] == (PREP_URL, "GET", *card)
    assert sequence[2] == (DISCOVERY_URL, "POST", "/")  # 向 B 提交
    prep_submit = sequence.index((PREP_URL, "POST", "/"))
    assert all(item == (DISCOVERY_URL, "POST", "/") for item in sequence[3:prep_submit])  # 中间全是查询 B 的状态
    assert all(item == (PREP_URL, "POST", "/") for item in sequence[prep_submit:])  # 之后全是查询 C 的状态

    # C 的输入来自 B 的产物
    prep_message = json.loads(lab.transport.exchanges[prep_submit].request.body)["params"]["message"]
    assert prep_message["metadata"] == {"skill_id": "build_prep_plan", "schema_version": "1"}
    assert prep_message["parts"][0]["data"]["contest"]["contest_id"] == report.contests[0]["contest_id"] == "ct-1002"

    assert [step.service for step in report.steps] == ["contest-discovery", "technical-prep"]
    assert all(step.state == "completed" and step.polls >= 1 and step.error is None for step in report.steps)
    assert [step.card_version for step in report.steps] == ["1.0.0", "1.0.0"]
    assert len(report.prep_plan["weeks"]) == 4

    # 同一业务过程的两个任务共享 contextId
    assert lab.discovery.tasks[report.steps[0].task_id].context_id == report.context_id
    assert lab.prep.tasks[report.steps[1].task_id].context_id == report.context_id


def test_specific_contest_can_be_selected(lab):
    async def main():
        report = await Coordinator(lab.transport, tokens=lab.tokens, poll_interval=0.02).run(
            {"topic": None, "within_days": 90, "weeks": 2, "contest_id": "ct-1001"}
        )
        await lab.transport.wait_idle()
        return report

    report = asyncio.run(main())
    assert report.status == "ok"
    assert [contest["contest_id"] for contest in report.contests] == ["ct-1001", "ct-1002"]  # 按报名截止日排序，95 天后的一场不在窗口内
    assert report.prep_plan["contest_id"] == "ct-1001"
    assert len(report.prep_plan["weeks"]) == 2


def test_discovery_failure_skips_prep(lab):
    lab.discovery.task_timeout = 0.01
    lab.discovery.work_duration = 0.5

    report = run(lab)

    assert report.status == "failed"
    assert report.error.startswith("TASK_TIMEOUT")
    assert report.prep_plan is None
    assert lab.transport.requests(PREP_URL, path="/") == []  # 没有向 C 提交任务


def test_prep_failure_keeps_contests(lab):
    lab.prep.verbosity = 20

    report = run(lab)

    assert report.status == "partial"
    assert report.contests
    assert report.prep_plan is None
    assert report.steps[1].error == "ARTIFACT_TOO_LARGE"


def test_missing_prep_token_fails_fast_without_retry(lab):
    del lab.tokens["technical-prep"]

    report = run(lab)

    assert report.status == "partial"
    assert report.steps[1].error == "http_401"
    assert report.error == "http_401: missing"
    assert len(lab.transport.requests(PREP_URL, path="/")) == 1  # 认证失败不重试


def test_no_matching_contests_stops_before_prep(lab):
    async def main():
        report = await Coordinator(lab.transport, tokens=lab.tokens, poll_interval=0.02).run(
            {"topic": "python", "within_days": 1, "weeks": 4}
        )
        await lab.transport.wait_idle()
        return report

    report = asyncio.run(main())
    assert report.status == "partial"
    assert report.error.startswith("no_contests")
    assert report.contests == []
    assert lab.transport.requests(PREP_URL, path="/") == []
