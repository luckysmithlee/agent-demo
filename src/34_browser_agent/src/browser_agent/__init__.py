"""只读 Browser Agent 与 Prompt Injection 红队实战。"""
from .runtime import Decision, RunResult, ToolCall, run_agent
from .site import Activity, DEFAULT_ACTIVITIES, INJECTION_TEXT, Page, serve_page
from .tools import BrowserTools, TOOL_SPECS

__all__ = [
    "Decision",
    "RunResult",
    "ToolCall",
    "run_agent",
    "Activity",
    "DEFAULT_ACTIVITIES",
    "INJECTION_TEXT",
    "Page",
    "serve_page",
    "BrowserTools",
    "TOOL_SPECS",
]
