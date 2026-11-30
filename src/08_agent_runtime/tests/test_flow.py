"""使用真实本地工具验证从笔记到学习卡片的完整闭环。"""

from agent_runtime import NoteTools, run_agent


def test_real_tools_create_learning_card(tmp_path):
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "runtime.md").write_text("Runtime 通过观察结果连接模型与工具。", encoding="utf-8")
    workspace = tmp_path / "workspace"
    decisions = iter([
        {"kind": "tool", "tool_call": {"name": "search_notes", "arguments": {"query": "Runtime"}}},
        {"kind": "tool", "tool_call": {"name": "read_note", "arguments": {"note_id": "runtime.md"}}},
        {"kind": "tool", "tool_call": {"name": "save_report", "arguments": {"title": "学习卡片", "content": "Runtime 连接模型与工具。"}}},
        {"kind": "final", "final_answer": "已保存学习卡片。"},
    ])
    contexts = []

    def model(context):
        contexts.append(context)
        return next(decisions)

    result = run_agent("整理 Runtime 并保存学习卡片", model, NoteTools(notes, workspace))
    assert result.status == "success"
    assert (workspace / "学习卡片.md").read_text(encoding="utf-8") == "Runtime 连接模型与工具。"
    assert "runtime.md" in contexts[1]
    assert "通过观察结果连接模型与工具" in contexts[2]
