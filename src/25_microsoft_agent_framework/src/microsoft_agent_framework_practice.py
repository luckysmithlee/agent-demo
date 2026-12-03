"""用同一个 Harness 会话规划并执行一项技术研究。"""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from agent_framework import (
    DEFAULT_HARNESS_INSTRUCTIONS,
    AgentModeProvider,
    FileSystemAgentFileStore,
    create_harness_agent,
    set_agent_mode,
    tool,
)
from agent_framework.openai import OpenAIChatClient

HARNESS_INSTRUCTIONS = (
    DEFAULT_HARNESS_INSTRUCTIONS
    + "\n规划时先用待办工具分解任务，把计划存入文件记忆的 plan.md，再总结计划。"
    "执行时读取计划，逐项核对工具结果并更新待办状态。"
)
AGENT_INSTRUCTIONS = (
    "你是技术研究员。使用 read_reference 核对 Workflows 和 Agent Harness 的职责及适用场景。"
    "用中文写一份短简报，给出选型示例并引用资料 URL。"
)

REFERENCES = {
    "workflows": (
        "Workflows 将执行单元连接成编排流程，适合需要显式规定步骤、路由或协作关系的任务。"
        "其中的执行单元可以是 Agent，也可以是普通业务逻辑。"
        "\nhttps://learn.microsoft.com/en-us/agent-framework/get-started/workflows"
    ),
    "harness": (
        "Agent Harness 为多步 Agent 任务组装规划模式、会话待办、文件记忆和上下文压缩等能力。"
        "Agent 可以在会话内根据中间结果调整计划和工具调用。"
        "\nhttps://learn.microsoft.com/en-us/agent-framework/concepts/harness"
    ),
}


@tool(name="read_reference")
def read_reference(topic: Literal["workflows", "harness"]) -> str:
    """按主题返回预先整理的官方资料摘要及来源 URL。"""
    return REFERENCES[topic]


async def run_research(client: OpenAIChatClient, memory_root: Path) -> None:
    """在终端审阅研究计划，获得确认后在原会话继续执行。"""
    agent = create_harness_agent(
        client=client,
        name="research-agent",
        harness_instructions=HARNESS_INSTRUCTIONS,
        agent_instructions=AGENT_INSTRUCTIONS,
        tools=[read_reference],
        max_context_window_tokens=32_000,
        max_output_tokens=4_096,
        file_memory_store=FileSystemAgentFileStore(memory_root),
        disable_web_search=True,
        # 由本地 Session 管理对话历史，下一轮显式带上前文。
        default_options={"store": False},
        # 模式由终端控制，避免模型自行跳过确认。
        mode_provider=AgentModeProvider(default_mode="plan", expose_mode_set=False),
    )
    session = agent.create_session()
    plan = await agent.run("规划如何比较 Workflows 和 Agent Harness 的适用场景，等待我确认。", session=session)
    print(plan.text)

    try:
        answer = input("执行上述计划？[y/N] ")
    except EOFError:
        return
    if answer.strip().lower() != "y":
        return

    set_agent_mode(session, "execute")
    report = await agent.run("请执行刚才的研究计划并给出简报。", session=session)
    print(report.text)


if __name__ == "__main__":
    with TemporaryDirectory(prefix="maf-research-") as memory_root:
        asyncio.run(run_research(OpenAIChatClient(), Path(memory_root)))
