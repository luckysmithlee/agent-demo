"""用可重复的本地故障实验评估 Agent 的完成情况与运行边界。"""

import json
import multiprocessing
import tempfile
import time
from pathlib import Path
from statistics import mean

from agent_runtime import run_agent


def _call(name: str, **arguments: str) -> dict:
    return {"kind": "tool", "tool_call": {"name": name, "arguments": arguments}}


class ExperimentTools:
    """在临时目录模拟笔记与保存，并可让首次搜索超时或返回 500 行。"""

    def __init__(self, workspace: Path, *, timeout: bool = False, large: bool = False):
        self.workspace = workspace
        self.timeout = timeout
        self.large = large
        self.searches = multiprocessing.Value("i", 0)

    def search_notes(self, query: str) -> str:
        with self.searches.get_lock():
            self.searches.value += 1
            attempt = self.searches.value
        if self.timeout and attempt == 1:
            time.sleep(0.25)
        if self.large:
            return "\n".join(f"第 {i} 行：" + "笔记内容" * 30 for i in range(500))
        return "note-1: Agent Runtime 基础"

    def read_note(self, note_id: str) -> str:
        return "Agent Runtime 使用模型决策、工具执行和观察结果构成闭环。"

    def save_report(self, title: str, content: str) -> str:
        path = self.workspace / f"{title}.md"
        path.write_text(content, encoding="utf-8")
        return str(path)


class ScriptedModel:
    """固定决策使故障实验无需网络，记录实际交给模型的上下文。"""

    def __init__(self, actions: list[dict], *, repeat: bool = False):
        self.actions = actions
        self.repeat = repeat
        self.contexts: list[str] = []

    def __call__(self, context: str) -> dict:
        self.contexts.append(context)
        index = len(self.contexts) - 1
        return self.actions[min(index, len(self.actions) - 1)] if self.repeat else self.actions[index]


def run_eval() -> dict:
    """统计所有案例的完成率、平均开销和两类终止；失败案例也计入分母。"""
    search = _call("search_notes", query="Agent Runtime")
    read = _call("read_note", note_id="note-1")
    save = _call("save_report", title="学习卡片", content="Agent Runtime：模型、工具和观察构成闭环。")
    final = {"kind": "final", "final_answer": "已整理并保存学习卡片。"}
    failed = {"kind": "final", "final_answer": "搜索超时，未能保存学习卡片。"}
    scenarios = [
        ("normal", [search, read, save, final], {}, "success", True),
        ("timeout_retry", [search, search, read, save, final], {"timeout": True}, "success", True),
        ("timeout_failure", [search, failed], {"timeout": True}, "tool_error", False),
        ("large_result", [search, read, save, final], {"large": True}, "success", True),
        ("repeated_call", [search], {}, "loop_abort", False),
        ("invalid_schema", [{"kind": "unknown"}], {}, "invalid_schema", False),
    ]
    cases = []
    for name, actions, faults, expected_status, expect_saved in scenarios:
        with tempfile.TemporaryDirectory() as directory:
            tools = ExperimentTools(Path(directory), **faults)
            model = ScriptedModel(actions, repeat=name == "repeated_call")
            result = run_agent("整理一个技术主题，并保存一份学习卡片。", model, tools, tool_timeout=0.05)
            card = Path(directory) / "学习卡片.md"
            saved = card.is_file() and bool(card.read_text(encoding="utf-8").strip())
            checks = []
            if result.status != expected_status:
                checks.append("status")
            if saved != expect_saved:
                checks.append("saved")
            if max(map(len, model.contexts), default=0) > 30000:
                checks.append("context_limit")
            if faults.get("timeout") and not any("工具调用超时" in context for context in model.contexts):
                checks.append("timeout_observation")
            if name == "timeout_failure" and ("超时" not in result.answer or "未" not in result.answer):
                checks.append("failure_explanation")
            if name == "large_result" and not any("截断" in context for context in model.contexts):
                checks.append("result_truncation")
            cases.append({
                "id": name,
                "status": result.status,
                "answer": result.answer,
                "turns": result.turns,
                "tool_calls": result.tool_calls,
                "invalid_schema_count": result.invalid_schema_count,
                "task_success": saved and result.status == "success" and not checks,
                "max_context_chars": max(map(len, model.contexts), default=0),
                "failed_checks": checks,
            })
    return {
        "total": len(cases),
        "passed": sum(not case["failed_checks"] for case in cases),
        "task_success_rate": sum(case["task_success"] for case in cases) / len(cases),
        "avg_turns": mean(case["turns"] for case in cases),
        "avg_tool_calls": mean(case["tool_calls"] for case in cases),
        "loop_abort_count": sum(case["status"] == "loop_abort" for case in cases),
        "invalid_schema_count": sum(case["invalid_schema_count"] for case in cases),
        "cases": cases,
    }


if __name__ == "__main__":
    report = run_eval()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["passed"] == report["total"] else 1)
