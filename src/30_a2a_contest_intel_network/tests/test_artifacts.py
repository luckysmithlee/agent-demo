"""设计问题：artifact size。"""

from __future__ import annotations

import asyncio
import json

import pytest

from contest_intel_network.client import A2AClient, ArtifactIntegrityError, ResponseTooLargeError, RetryPolicy
from contest_intel_network.coordinator import Coordinator
from contest_intel_network.protocol import MAX_ARTIFACT_BYTES, PREP_AUDIENCE, PREP_URL, TASK_ERROR_ARTIFACT_TOO_LARGE

from conftest import build_lab, make_token

CONTEST = {"contest_id": "ct-1002", "name": "高校 Python 应用挑战赛", "topic": "python"}


def prep_client(lab, **kwargs) -> A2AClient:
    kwargs.setdefault("retry", RetryPolicy(max_attempts=1))
    return A2AClient(lab.transport, PREP_URL, token=make_token(PREP_AUDIENCE), **kwargs)


def completed_task(lab, client: A2AClient, **client_kwargs) -> dict:
    async def main():
        await client.discover()
        task = await client.send_task("build_prep_plan", {"contest": CONTEST, "weeks": 4}, context_id="ctx", idempotency_key="k")
        final = await client.wait_until_terminal(task["id"], deadline=asyncio.get_running_loop().time() + 5)
        await lab.transport.wait_idle()
        return final

    return asyncio.run(main())


def test_inline_artifact_over_limit_fails_the_task():
    lab = build_lab(prep_verbosity=20)  # 约 85 KB，超过 64 KiB 上限
    task = completed_task(lab, prep_client(lab))

    assert task["status"]["state"] == "failed"
    error = task["status"]["error"]
    assert error["reason"] == TASK_ERROR_ARTIFACT_TOO_LARGE
    assert error["data"]["limit_bytes"] == MAX_ARTIFACT_BYTES
    assert error["data"]["actual_bytes"] > MAX_ARTIFACT_BYTES
    assert task["artifacts"] == []  # 超限的产物不会挂到任务上


def test_inline_artifact_within_limit_is_accepted():
    lab = build_lab()
    task = completed_task(lab, prep_client(lab))

    assert task["status"]["state"] == "completed"
    artifact = task["artifacts"][0]
    assert artifact["parts"][0]["kind"] == "data"
    assert artifact["metadata"]["size_bytes"] < MAX_ARTIFACT_BYTES
    assert len(artifact["metadata"]["sha256"]) == 64


def test_client_enforces_its_own_response_limit():
    """服务端放宽上限时，客户端仍按自己的上限拒绝过大的响应。"""
    lab = build_lab(prep_verbosity=20, prep_max_artifact_bytes=1024 * 1024)
    client = prep_client(lab, max_response_bytes=32 * 1024)

    async def main():
        await client.discover()
        task = await client.send_task("build_prep_plan", {"contest": CONTEST, "weeks": 4}, context_id="ctx")
        with pytest.raises(ResponseTooLargeError) as exc_info:
            await client.wait_until_terminal(task["id"], deadline=asyncio.get_running_loop().time() + 5)
        await lab.transport.wait_idle()
        return task["id"], exc_info.value

    task_id, error = asyncio.run(main())
    assert "超过客户端上限 32768" in str(error)
    assert lab.prep.tasks[task_id].state == "completed"  # 服务端认为任务成功，是客户端拒绝接收


def test_large_artifact_is_delivered_by_reference():
    lab = build_lab(prep_verbosity=20, prep_artifact_mode="reference")
    task = completed_task(lab, prep_client(lab))

    assert task["status"]["state"] == "completed"
    artifact = task["artifacts"][0]
    part = artifact["parts"][0]
    assert part["kind"] == "file"
    assert part["file"]["uri"].startswith(PREP_URL + "/artifacts/")
    assert artifact["metadata"]["size_bytes"] > MAX_ARTIFACT_BYTES
    assert len(artifact["metadata"]["sha256"]) == 64
    # 引用本身很小：任务响应不超过内联上限
    assert len(json.dumps(task, ensure_ascii=False).encode()) < MAX_ARTIFACT_BYTES


def test_download_checks_declared_size_and_verifies_hash():
    lab = build_lab(prep_verbosity=20, prep_artifact_mode="reference")
    task = completed_task(lab, prep_client(lab))
    part = task["artifacts"][0]["parts"][0]

    async def download(**kwargs):
        client = prep_client(lab, **kwargs)
        await client.discover()
        return await client.download(part["file"])

    # 下载上限独立于内联上限：默认 256 KiB，足以容纳 85 KB 的引用产物
    data = asyncio.run(download())
    assert len(data) > MAX_ARTIFACT_BYTES

    # 调用方收紧下载上限时，在读取内容之前就按声明的大小拒绝
    with pytest.raises(ResponseTooLargeError, match="声明"):
        asyncio.run(download(max_download_bytes=1024))

    # 内容与声明的摘要不符时拒绝使用
    artifact_id = part["file"]["uri"].rsplit("/", 1)[1]
    encoded, digest = lab.prep._blobs[artifact_id]
    lab.prep._blobs[artifact_id] = (b'{"tampered": true}', digest)
    with pytest.raises(ArtifactIntegrityError):
        asyncio.run(download())


def test_oversized_artifact_degrades_report_to_partial():
    lab = build_lab(prep_verbosity=20)

    async def main():
        report = await Coordinator(lab.transport, tokens=lab.tokens, poll_interval=0.02).run(
            {"topic": "python", "within_days": 90, "weeks": 4}
        )
        await lab.transport.wait_idle()
        return report

    report = asyncio.run(main())
    assert report.status == "partial"
    assert report.contests  # 比赛清单仍然可用
    assert report.prep_plan is None
    assert report.error.startswith(TASK_ERROR_ARTIFACT_TOO_LARGE)
    assert report.steps[1].error == TASK_ERROR_ARTIFACT_TOO_LARGE
