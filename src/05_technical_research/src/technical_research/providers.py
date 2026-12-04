"""连接 DeepSeek 对话接口和 Exa 公开检索工具。"""

import json
import re
from collections.abc import Callable
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from agent_common import get_settings
from openai import APIError, OpenAI

from .agent import SearchHit

SEARCH_TOOL = {
    "type": "function",
    "function": {
        "name": "search_web",
        "description": "检索可追溯的技术资料，返回页面标题、URL、证据片段和编号。",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "针对某个研究角度的查询"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    },
}


def effective_model(settings) -> str:
    """返回实际发给接口的模型名，可能与配置里的名字不同。

    仅为官方端点兼容仓库的旧模型名，自定义网关可以继续定义自己的别名。
    抽成独立函数，是为了让评测报告能记录真实使用的模型：只读配置会把
    ``deepseek-v4.1-flash`` 记成实际请求的 ``deepseek-flash``。
    """
    model = settings.model
    if urlsplit(settings.base_url).hostname == "api.deepseek.com" and model == "deepseek-v4.1-flash":
        return "deepseek-flash"
    return model


def build_completer(*, enable_search: bool = True) -> Callable[[list[dict]], dict]:
    """构造 DeepSeek 单步模型调用，可省略搜索工具以隔离角色权限。"""
    settings = get_settings()
    if not settings.is_configured:
        raise RuntimeError("请在仓库根目录的 .env 中配置 DEEPSEEK_API_KEY")
    client = OpenAI(api_key=settings.api_key, base_url=settings.base_url, timeout=40, max_retries=0)
    model = effective_model(settings)

    tool_options = {"tools": [SEARCH_TOOL]} if enable_search else {}

    def complete(messages: list[dict]) -> dict:
        try:
            response = client.chat.completions.create(
                model=model,
                messages=messages,
                response_format={"type": "json_object"},
                extra_body={"thinking": {"type": "disabled"}},
                temperature=0,
                max_tokens=2200,
                **tool_options,
            )
        except APIError as exc:
            status = getattr(exc, "status_code", None)
            detail = f"HTTP {status}" if status else type(exc).__name__
            raise RuntimeError(f"DeepSeek 模型调用失败（{detail}）") from exc
        if not response.choices:
            raise RuntimeError("DeepSeek 模型未返回候选结果")
        return response.choices[0].message.model_dump(exclude_none=True)

    return complete


def _read_exa_hits(text: str) -> list[SearchHit]:
    """提取 Exa 搜索工具文本返回中的页面与证据片段。"""
    hits = []
    for block in text.strip().split("\n\n---\n\n"):
        title_line, separator, rest = block.partition("\n")
        url_line, _, metadata = rest.partition("\n")
        if not separator or not title_line.startswith("Title:") or not url_line.startswith("URL:"):
            continue
        excerpt = re.split(r"(?m)^(?:Highlights|Text):[ \t]*", metadata, maxsplit=1)
        if len(excerpt) == 2 and excerpt[1].strip():
            hits.append(SearchHit(
                title_line.removeprefix("Title:").strip(),
                url_line.removeprefix("URL:").strip(),
                excerpt[1].strip()[:1200],
            ))
    return hits


def _read_exa_result(raw: str) -> list[SearchHit]:
    """读取公开 MCP 的单次调用应答，兼容 JSON 和 SSE 两种传输格式。"""
    if not raw.lstrip().startswith("{"):
        # SSE 可能先推送通知，只有相同请求 ID 的消息才是工具结果。
        events = (json.loads(line[5:]) for line in raw.splitlines() if line.startswith("data:"))
        reply = next((event for event in events if event.get("id") == 1), {})
    else:
        reply = json.loads(raw)
    result = reply.get("result") or {}
    if "error" in reply or result.get("isError"):
        raise RuntimeError("Exa 搜索工具返回错误")
    return [
        hit
        for part in result.get("content", [])
        if part.get("type") == "text"
        for hit in _read_exa_hits(part["text"])
    ]


def search_web(query: str) -> list[SearchHit]:
    """将查询发送到 Exa，返回带证据的候选页面。"""
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "web_search_exa",
            "arguments": {
                "query": query,
                "objective": "优先查找与查询直接相关的官方文档、标准、原始论文和项目维护者文章，返回可引用的证据片段。",
                "numResults": 10,
            },
        },
    }
    request = Request(
        "https://mcp.exa.ai/mcp",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
    )
    try:
        with urlopen(request, timeout=18) as response:
            return _read_exa_result(response.read().decode())
    except HTTPError as exc:
        raise RuntimeError(f"Exa 检索失败（HTTP {exc.code}）") from exc
    except (OSError, ValueError, AttributeError, KeyError, TypeError) as exc:
        raise RuntimeError(f"Exa 检索失败（{type(exc).__name__}）") from exc
