"""通过进程内客户端验证协会 MCP 服务的协议行为和权限边界。"""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from threading import Event

import pytest
from association_toolkit import JsonLogger, MemoryStore, StaticApprover, Toolkit, build_tools
from mcp import Client

from club_server import create_server
from club_service import ClubService


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def draft_args() -> dict:
    return {
        "title": "协会分享会",
        "room_id": "A201",
        "start_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
        "hours": 2,
        "attendees": 20,
        "idempotency_key": "draft:sharing-session",
    }


@pytest.fixture
def club_state() -> tuple[ClubService, MemoryStore, JsonLogger]:
    drafts = MemoryStore()
    logger = JsonLogger()
    toolkit = Toolkit(
        build_tools(drafts=drafts),
        approver=StaticApprover("pending"),
        logger=logger,
        idempotency=MemoryStore(),
    )
    return ClubService(toolkit), drafts, logger


@pytest.mark.anyio
async def test_read_tools_and_capabilities():
    async with Client(create_server()) as client:
        assert client.protocol_version >= "2026-07-28"
        tools = (await client.list_tools()).tools
        assert {tool.name for tool in tools} == {
            "search_club_docs", "get_room_status", "estimate_budget"
        }
        assert all(tool.annotations.read_only_hint is True for tool in tools)

        search = await client.call_tool("search_club_docs", {"query": "预算"})
        room = await client.call_tool("get_room_status", {"room_id": "A201"})
        budget = await client.call_tool("estimate_budget", {"attendees": 20, "hours": 2})

        assert all(not result.is_error for result in (search, room, budget))
        assert search.structured_content["result"]["hits"]
        assert room.structured_content["result"]["room"]["available"] is True
        assert budget.structured_content["result"]["total_yuan"] == 946

        templates = await client.list_resource_templates()
        assert {item.uri_template for item in templates.resource_templates} == {
            "club://rules/{name}", "club://templates/{name}"
        }
        rules = await client.read_resource("club://rules/budget")
        template = await client.read_resource("club://templates/event-notice")
        assert "预算" in rules.contents[0].text
        assert template.contents[0].text.strip()

        assert [prompt.name for prompt in (await client.list_prompts()).prompts] == ["event_review"]
        event_id = "evt_000000000001"
        prompt = await client.get_prompt("event_review", {"event_id": event_id})
        assert prompt.messages[0].role == "user"
        assert event_id in prompt.messages[0].content.text


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("search_club_docs", {}),
        ("get_room_status", {}),
        ("estimate_budget", {"attendees": 20}),
        ("estimate_budget", {"attendees": 0, "hours": 2}),
        ("estimate_budget", {"attendees": 2001, "hours": 2}),
        ("estimate_budget", {"attendees": 20, "hours": 24.5}),
        ("estimate_budget", {"attendees": 20, "hours": 1.25}),
    ],
)
async def test_rejects_missing_or_out_of_range_parameters(tool, args):
    async with Client(create_server()) as client:
        result = await client.call_tool(tool, args)
    assert result.is_error is True


@pytest.mark.anyio
async def test_role_filters_discovery_and_direct_calls(club_state, draft_args):
    service, drafts, _ = club_state
    async with Client(create_server(service, role="reader")) as reader:
        assert "create_event_draft" not in {tool.name for tool in (await reader.list_tools()).tools}
        denied_draft = await reader.call_tool("create_event_draft", draft_args)
        assert denied_draft.is_error is True
        assert drafts.keys() == []

    async with Client(create_server(service, role="organizer")) as organizer:
        tools = {tool.name: tool for tool in (await organizer.list_tools()).tools}
        assert tools["create_event_draft"].annotations.read_only_hint is False
        assert "publish_event" not in tools
        draft = await organizer.call_tool("create_event_draft", draft_args)
        assert draft.is_error is not True
        event_id = draft.structured_content["result"]["event_id"]

        denied_publish = await organizer.call_tool("publish_event", {"event_id": event_id})
        assert denied_publish.is_error is True
        assert drafts.get(event_id)["status"] == "draft"


@pytest.mark.anyio
async def test_publish_waits_for_approval_and_replays_duplicates(club_state, draft_args):
    service, drafts, logger = club_state
    async with Client(create_server(service, role="publisher")) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        assert tools["publish_event"].annotations.read_only_hint is False
        assert set(tools["publish_event"].input_schema["properties"]) == {"event_id"}
        draft = await client.call_tool("create_event_draft", draft_args)
        event_id = draft.structured_content["result"]["event_id"]
        args = {"event_id": event_id}

        forged = await client.call_tool("publish_event", {**args, "approved": True})
        assert forged.is_error or forged.structured_content["status"] == "pending_approval"
        assert drafts.get(event_id)["status"] == "draft"

        first, duplicate = await asyncio.gather(
            client.call_tool("publish_event", args), client.call_tool("publish_event", args)
        )
        approval_id = first.structured_content["approval_id"]
        assert approval_id
        assert first.structured_content["status"] == "pending_approval"
        assert duplicate.structured_content["status"] == "pending_approval"
        assert duplicate.structured_content["approval_id"] == approval_id
        assert drafts.get(event_id)["status"] == "draft"

        approved = await service.resolve_publish_approval(approval_id, "approved", actor="秘书长")
        assert approved.status == "ok"
        replay = await client.call_tool("publish_event", args)
        assert replay.structured_content["status"] == "replayed"
        assert replay.structured_content["result"]["status"] == "published"
        assert drafts.get(event_id)["approval_id"] == approval_id
        assert sum(record["event"] == "approval.requested" for record in logger.records) == 1
        assert any(
            record["event"] == "approval.decided"
            and record.get("approval_id") == approval_id
            and record["decided_by"] == "秘书长"
            and record["decision"] == "approved"
            for record in logger.records
        )


@pytest.mark.anyio
async def test_rejected_approval_leaves_draft_unpublished(club_state, draft_args):
    service, drafts, _ = club_state
    async with Client(create_server(service, role="publisher")) as client:
        draft = await client.call_tool("create_event_draft", draft_args)
        event_id = draft.structured_content["result"]["event_id"]
        pending = await client.call_tool("publish_event", {"event_id": event_id})
        approval_id = pending.structured_content["approval_id"]

        rejected = await service.resolve_publish_approval(approval_id, "rejected", actor="秘书长")
        assert rejected.status == "rejected"

    assert drafts.get(event_id)["status"] == "draft"


@pytest.mark.anyio
async def test_reports_read_tool_timeout():
    release = Event()
    tools = build_tools(drafts=MemoryStore())
    search = tools["search_docs"]

    def blocked_search(args, ctx):
        # 显式等待测试释放，使工具超时与机器运行速度无关。
        release.wait(timeout=5)
        return search.handler(args, ctx)

    tools["search_docs"] = replace(search, handler=blocked_search, timeout_s=0.05)
    service = ClubService(Toolkit(
        tools,
        approver=StaticApprover("pending"),
        logger=JsonLogger(),
        idempotency=MemoryStore(),
    ))
    try:
        async with Client(create_server(service), read_timeout_seconds=3) as client:
            result = await client.call_tool("search_club_docs", {"query": "预算"})
        assert result.is_error is True
        assert result.structured_content["error"]["code"] == "timeout"
        assert result.structured_content["error"]["retryable"] is True
    finally:
        release.set()
