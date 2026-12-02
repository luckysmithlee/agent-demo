"""通过 MCP 暴露加法工具、协会规则和摘要提示词。"""

from mcp.server import MCPServer

mcp = MCPServer("Club Demo")


@mcp.tool()
def add(a: int, b: int) -> int:
    """返回两个整数的和。"""
    return a + b


@mcp.resource("club://rule/{name}")
def rule(name: str) -> str:
    """按 URI 中的名称读取协会规则，缺少规则时返回提示。"""
    rules = {
        "budget": "预算超过指定额度需要二次审批。",
        "publish": "活动发布前必须完成负责人审核。",
    }
    return rules.get(name, "Rule not found")


@mcp.prompt()
def summarize(text: str) -> str:
    """将原文填入要求输出三点的摘要提示词。"""
    return f"请把下面内容压缩为三点：\n\n{text}"


if __name__ == "__main__":
    mcp.run()
