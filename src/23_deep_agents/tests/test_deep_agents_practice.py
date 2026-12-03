"""用预设模型消息验证真实 Harness 的工具执行和文件状态。"""

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, ToolMessage

from deep_agents_practice import build_agent


class ScriptedChatModel(FakeMessagesListChatModel):
    """接受 Harness 绑定的工具，按顺序重放预设的调用和答复。"""

    def bind_tools(self, tools, **kwargs):
        return self


def test_search_and_save_evidence():
    evidence = "[FAQ-01] 报名：活动须在开始前一天 18:00 前通过活动表单报名。"
    model = ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[{"name": "search_docs", "args": {"query": "活动表单"}, "id": "search"}],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "write_file",
                        "args": {"file_path": "/evidence.md", "content": evidence},
                        "id": "write",
                    }
                ],
            ),
            AIMessage(content="请在活动开始前一天 18:00 前报名。[FAQ-01]"),
        ]
    )

    result = build_agent(model).invoke(
        {"messages": [{"role": "user", "content": "协会活动什么时候截止报名？"}]}
    )

    observations = {
        message.tool_call_id: message.content
        for message in result["messages"]
        if isinstance(message, ToolMessage)
    }
    assert observations["search"] == evidence
    assert result["files"]["/evidence.md"]["content"] == evidence
    assert "[FAQ-01]" in result["messages"][-1].text
