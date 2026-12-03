"""用内置文件工具保存协会资料的检索证据。"""

import argparse

from deepagents import create_deep_agent
from langchain_core.language_models import BaseChatModel


DOCS = (
    "[FAQ-01] 报名：活动须在开始前一天 18:00 前通过活动表单报名。",
    "[FAQ-02] 签到：活动当天在入口处出示报名确认信息，现场完成签到。",
)


def search_docs(query: str) -> str:
    """按单个关键词检索示例协会资料，返回含原文编号的匹配条目。"""
    keyword = query.strip().casefold()
    if not keyword:
        return "请提供关键词。"
    matches = [doc for doc in DOCS if keyword in doc.casefold()]
    return "\n".join(matches) or "未找到匹配的示例资料。"


def build_agent(model: str | BaseChatModel):
    """用指定的工具调用模型构建研究 Agent，文件保存在默认的图状态中。"""
    return create_deep_agent(
        model=model,
        tools=[search_docs],
        system_prompt=(
            "你是协会资料研究助手。针对每项问题，用单个关键词调用 search_docs。"
            "使用 write_file 将检索到的原文及资料编号写入 /evidence.md，再用中文答复并引用编号。"
            "资料未覆盖的问题请明确说明。"
        ),
    )


def main() -> None:
    """运行一轮检索，打印最终答复和本轮虚拟工作区中的证据。"""
    parser = argparse.ArgumentParser(description="运行 Deep Agents 资料研究实战。")
    parser.add_argument("--model", default="anthropic:claude-sonnet-4-6", help="模型名称，格式为 provider:model。")
    args = parser.parse_args()

    result = build_agent(args.model).invoke(
        {"messages": [{"role": "user", "content": "协会活动什么时候截止报名？当天怎么签到？"}]}
    )
    print(result["messages"][-1].text)
    evidence = result.get("files", {}).get("/evidence.md")
    if evidence:
        print("\n/evidence.md")
        print(evidence["content"])


if __name__ == "__main__":
    main()
