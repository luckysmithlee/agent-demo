"""用 OpenAI Agents SDK 的 Session 延续两轮对话。"""

import asyncio

from agents import Agent, Runner, SQLiteSession


async def main() -> None:
    """调用默认 OpenAI 模型完成两轮对话，依次打印各轮回答。"""
    agent = Agent(name="Assistant", instructions="用中文简洁回答。")
    session = SQLiteSession("club_member_001")

    first = await Runner.run(agent, "我正在准备 Agent 入门分享会。", session=session)
    print(first.final_output)

    # 复用 Session，让 SDK 把上一轮的消息加入本轮输入。
    second = await Runner.run(agent, "我刚才说我要准备什么？", session=session)
    print(second.final_output)


if __name__ == "__main__":
    asyncio.run(main())
