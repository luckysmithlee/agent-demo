"""运行四个 SDK 示例，观察工具结果和控制权如何流转。"""

import argparse

from agents import Agent, ModelSettings, RunConfig, Runner, function_tool

from event_rules import find_event_rule


@function_tool
def get_event_rule(topic: str) -> str:
    """查询协会活动规则，topic 使用 budget（预算）或 publish（公开发布）。"""
    return find_event_rule(topic)


def build_demos() -> dict[str, tuple[Agent, str]]:
    """为每种模式构建起始 Agent 和固定示例问题。"""
    basic = Agent(
        name="Association Assistant",
        instructions="你是计算机协会的助手。用中文准确回答，并明确标记未知事实。",
    )
    # 让固定问题触发首次工具调用，SDK 默认在工具执行后恢复自动选择。
    required = ModelSettings(tool_choice="required")
    event = Agent(
        name="Event Assistant",
        instructions="用 get_event_rule 查询协会规则，根据结果用中文回答。未知时明确说明。",
        tools=[get_event_rule],
        model_settings=required,
    )
    research = event.clone(name="Research Agent")
    manager = Agent(
        name="Manager",
        instructions="把活动规则查询交给 research_event_rule，再根据结果用中文答复会员。",
        tools=[
            research.as_tool(
                tool_name="research_event_rule",
                tool_description="委托 Research Agent 查证活动规则并返回结果。",
            )
        ],
        model_settings=required,
    )
    triage = Agent(
        name="Triage Agent",
        instructions="把活动规则问题交接给 Research Agent，由它直接答复会员。",
        handoffs=[research],
        model_settings=required,
    )
    event_question = "活动公开发布前有什么要求？"
    return {
        "basic": (basic, "给新成员解释一下什么是 Agent。"),
        "tool": (event, event_question),
        "manager": (manager, event_question),
        "handoff": (triage, event_question),
    }


def main() -> None:
    """用 SDK 默认模型运行所选示例，打印回答和结束本次运行的 Agent。"""
    demos = build_demos()
    parser = argparse.ArgumentParser(description="运行一个 OpenAI Agents SDK 实战。")
    parser.add_argument("demo", choices=demos)
    demo = parser.parse_args().demo
    agent, question = demos[demo]
    result = Runner.run_sync(
        agent, question, run_config=RunConfig(workflow_name=f"协会 SDK 实战 · {demo}")
    )
    print(result.final_output)
    print(f"最终 Agent：{result.last_agent.name}")


if __name__ == "__main__":
    main()
