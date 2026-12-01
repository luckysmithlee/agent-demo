"""验证运行轮次上限、模型用量与产物顺序。"""

import json

from file_research_agent.runtime import MAX_MODEL_TURNS, ModelTurn, run_research


def test_run_writes_intermediate_notes_then_report(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "design.md").write_text("草案\n生效门槛\n850 ms\n附录\n", encoding="utf-8")
    (corpus / "archive.md").write_text("无关全文\n", encoding="utf-8")
    actions = iter([
        ("write_report", {"content": "过早的报告"}),
        ("list_files", {}),
        ("search_files", {"query": "生效门槛"}),
        ("read_section", {"file": "design.md", "start_line": 2, "end_line": 3}),
        ("write_notes", {"content": "已找到门槛。"}),
        ("write_report", {"content": "- 延迟门槛是 850 ms（design.md:L3）。"}),
    ])
    output = tmp_path / "output"

    def model(messages):
        action, args = next(actions)
        context = "".join(message["content"] for message in messages)
        assert "无关全文" not in context
        if action == "list_files":
            observation = json.loads(messages[-1]["content"])
            assert "error" in observation
            assert observation["turns_remaining"] == MAX_MODEL_TURNS - 1
        if action == "read_section":
            assert "850 ms" not in context
        if action == "write_report" and (output / "notes.md").exists():
            assert not (output / "report.md").exists()
            assert "850 ms" in context
        return ModelTurn(json.dumps({"action": action, "args": args}, ensure_ascii=False), 10)

    metrics = run_research("延迟门槛是多少？", model, corpus, output)
    assert metrics["status"] == "success"
    assert metrics["model_turns"] == 6
    assert metrics["total_tokens"] == 60
    assert metrics["files_read"] == 1
    assert metrics["characters_read"] == len("生效门槛\n850 ms\n")
    assert metrics["search_files_scanned"] == 2
    assert metrics["elapsed_seconds"] >= 0
    assert (output / "notes.md").read_text(encoding="utf-8") == "已找到门槛。"
    assert "850 ms" in (output / "report.md").read_text(encoding="utf-8")
    assert json.loads((output / "metrics.json").read_text(encoding="utf-8")) == metrics


def test_turn_limit_counts_invalid_decisions_and_missing_usage(tmp_path):
    output = tmp_path / "run"
    model_calls = 0

    def model(_messages):
        nonlocal model_calls
        model_calls += 1
        return ModelTurn("无效决策", None if model_calls == 1 else 10)

    metrics = run_research("研究问题", model, tmp_path, output)
    assert metrics["status"] == "turn_limit"
    assert metrics["model_turns"] == model_calls == MAX_MODEL_TURNS == 20
    assert metrics["total_tokens"] is None
    assert not (output / "notes.md").exists()
    assert not (output / "report.md").exists()
    assert (output / "read_log.jsonl").read_text(encoding="utf-8") == ""
