"""通过 SDK 客户端验证 MCP 能力的发现和调用。"""

import asyncio

from mcp import Client

from server import mcp


def test_club_server() -> None:
    async def check() -> None:
        async with Client(mcp) as client:
            assert [tool.name for tool in (await client.list_tools()).tools] == ["add"]
            result = await client.call_tool("add", {"a": 1, "b": 2})
            assert result.structured_content == {"result": 3}

            templates = await client.list_resource_templates()
            assert [template.uri_template for template in templates.resource_templates] == [
                "club://rule/{name}"
            ]
            for name, expected in (
                ("budget", "预算超过指定额度需要二次审批。"),
                ("publish", "活动发布前必须完成负责人审核。"),
                ("unknown", "Rule not found"),
            ):
                resource = await client.read_resource(f"club://rule/{name}")
                assert resource.contents[0].text == expected

            assert [prompt.name for prompt in (await client.list_prompts()).prompts] == ["summarize"]
            prompt = await client.get_prompt("summarize", {"text": "活动已通过审核。"})
            assert prompt.messages[0].role == "user"
            assert prompt.messages[0].content.text == "请把下面内容压缩为三点：\n\n活动已通过审核。"

    asyncio.run(check())
