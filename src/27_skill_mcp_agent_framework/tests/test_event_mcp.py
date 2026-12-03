"""通过 SDK 客户端验证 MCP 工具发现、调用和响应边界。"""

import asyncio
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from threading import Event

import anyio
import pytest
from association_toolkit import JsonLogger, MemoryStore, StaticApprover, Toolkit, build_tools
from association_toolkit import tools as toolkit_tools
from association_toolkit.toolkit import DEFAULT_MAX_RESULT_CHARS
from club_service import ClubService
from mcp import Client
from mcp.shared.exceptions import MCPError
from mcp.types import REQUEST_TIMEOUT

from event_practice.server import create_server


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def drafts():
    return MemoryStore()


@pytest.fixture
def draft_args():
    return {
        "title": "协会技术分享会",
        "room_id": "A201",
        "start_at": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
        "hours": 2,
        "attendees": 100,
        "idempotency_key": "test-sharing-draft",
    }


def _service(tools):
    return ClubService(Toolkit(
        tools, approver=StaticApprover("pending"), logger=JsonLogger(), idempotency=MemoryStore(),
    ))


@pytest.mark.anyio
async def test_valid_mcp_calls_share_sample_facts():
    async with Client(create_server()) as client:
        rules = await client.call_tool("search_rules", {"query": "审批 会议室 预算"})
        room = await client.call_tool("get_room_status", {"room_id": "A201"})
        standard = await client.call_tool("estimate_budget", {"attendees": 100, "hours": 2})
        selected = await client.call_tool(
            "estimate_budget", {"attendees": 100, "hours": 2, "room_id": "A201"},
        )
        missing_room = await client.call_tool(
            "estimate_budget", {"attendees": 100, "hours": 2, "room_id": "X999"},
        )

    for response in (rules, room, standard, selected):
        assert response.is_error is False
        assert response.structured_content["status"] == "ok"
        assert json.loads(response.content[0].text) == response.structured_content
    rule_ids = {hit["doc_id"] for hit in rules.structured_content["result"]["hits"]}
    assert {"doc-01", "doc-02", "doc-03"} <= rule_ids
    assert room.structured_content["result"]["room"]["capacity"] == 120
    assert standard.structured_content["result"]["total_yuan"] == 2970
    assert selected.structured_content["result"]["total_yuan"] == 3190
    assert missing_room.is_error is True
    assert missing_room.structured_content["error"]["code"] == "room_not_found"


@pytest.mark.anyio
@pytest.mark.parametrize(("tool", "args"), [
    ("search_rules", {}),
    ("get_room_status", {"room_id": "-"}),
    ("estimate_budget", {"attendees": 100}),
    ("estimate_budget", {"attendees": 100, "hours": 1.25}),
])
async def test_invalid_mcp_arguments(tool, args):
    async with Client(create_server()) as client:
        result = await client.call_tool(tool, args)
    assert result.is_error is True


@pytest.mark.anyio
async def test_role_filters_discovery_and_direct_calls(drafts, draft_args):
    service = _service(build_tools(drafts=drafts))
    read_tools = {"search_rules", "get_room_status", "estimate_budget"}
    async with Client(create_server(service)) as reader:
        assert {tool.name for tool in (await reader.list_tools()).tools} == read_tools
        denied = await reader.call_tool("create_event_draft", draft_args)
        assert denied.is_error is True
    async with Client(create_server(service, role="organizer")) as organizer:
        tools = {tool.name: tool for tool in (await organizer.list_tools()).tools}
        assert tools.keys() == read_tools | {"create_event_draft"}
        assert tools["create_event_draft"].annotations.idempotent_hint is True
        denied = await organizer.call_tool("publish_event", {"event_id": "evt_000000000001"})
        assert denied.is_error is True
    assert drafts.keys() == []


@pytest.mark.anyio
async def test_empty_search_is_successful():
    async with Client(create_server()) as client:
        result = await client.call_tool("search_rules", {"query": "zvxnomatchingrule"})
    assert result.is_error is False
    assert result.structured_content["result"]["hits"] == []
    assert result.structured_content["result_truncated"] is False


@pytest.mark.anyio
async def test_oversized_search_keeps_a_bounded_preview(monkeypatch):
    sample = replace(toolkit_tools.DOCS[0], title="审批" * DEFAULT_MAX_RESULT_CHARS)
    monkeypatch.setattr(toolkit_tools, "DOCS", (sample,))
    async with Client(create_server()) as client:
        response = await client.call_tool("search_rules", {"query": "审批"})

    envelope = response.structured_content
    result = envelope["result"]
    assert response.is_error is False
    assert envelope["result_truncated"] is True
    assert result["truncated"] is True and result["total_chars"] > DEFAULT_MAX_RESULT_CHARS
    assert "hits" not in result and result["preview"].endswith("…")
    assert len(json.dumps(result, ensure_ascii=False)) <= DEFAULT_MAX_RESULT_CHARS


@pytest.mark.anyio
async def test_client_deadline_raises_mcp_timeout():
    class SlowService(ClubService):
        async def call(self, name, args, *, idempotency_key=None):
            if name == "search_docs":
                await anyio.sleep_forever()
            return await super().call(name, args, idempotency_key=idempotency_key)

    async with Client(create_server(SlowService())) as client:
        await client.list_tools()
        with pytest.raises(MCPError) as timeout:
            await client.call_tool("search_rules", {"query": "预算"}, read_timeout_seconds=0.05)
        assert timeout.value.code == REQUEST_TIMEOUT
        assert (await client.call_tool("get_room_status", {"room_id": "A201"})).is_error is False


@pytest.mark.anyio
async def test_server_timeout_is_a_retryable_tool_error(drafts):
    release = Event()
    tools = build_tools(drafts=drafts)
    search = tools["search_docs"]

    def blocked_search(args, ctx):
        # 用事件阻塞处理器，让服务器超时路径可独立于客户端截止时间测试。
        release.wait(timeout=5)
        return search.handler(args, ctx)

    tools["search_docs"] = replace(search, handler=blocked_search, timeout_s=0.05)
    try:
        async with Client(create_server(_service(tools)), read_timeout_seconds=2) as client:
            response = await client.call_tool("search_rules", {"query": "预算"})
    finally:
        release.set()

    assert response.is_error is True
    error = response.structured_content["error"]
    assert error["code"] == "timeout" and error["retryable"] is True


@pytest.mark.anyio
async def test_concurrent_drafts_replay_and_changed_arguments_conflict(drafts, draft_args):
    service = _service(build_tools(drafts=drafts))
    async with Client(create_server(service, role="organizer")) as client:
        incomplete = {key: value for key, value in draft_args.items() if key != "idempotency_key"}
        assert (await client.call_tool("create_event_draft", incomplete)).is_error is True
        assert drafts.keys() == []

        responses = await asyncio.gather(
            client.call_tool("create_event_draft", draft_args),
            client.call_tool("create_event_draft", draft_args),
        )
        conflict = await client.call_tool("create_event_draft", {**draft_args, "title": "不同主题"})

    assert all(response.is_error is False for response in responses)
    first, second = (response.structured_content for response in responses)
    assert {first["status"], second["status"]} == {"ok", "replayed"}
    assert first["result"] == second["result"]
    assert first["result"]["status"] == "draft"
    assert first["result"]["estimated_total_yuan"] == 3190
    assert drafts.keys() == [first["result"]["event_id"]]
    assert conflict.is_error is True
    assert conflict.structured_content["error"]["code"] == "idempotency_conflict"
