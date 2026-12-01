"""通过正式运行入口核对四项实验及实际送入生成器的上下文。"""

import json

from association_learning_assistant import runtime
from association_learning_assistant.__main__ import run_experiments


def test_integrated_experiments(tmp_path, monkeypatch):
    contexts = []
    generate = runtime._generate

    def record(serialized):
        contexts.append(json.loads(serialized))
        return generate(serialized)

    monkeypatch.setattr(runtime, "_generate", record)
    report = run_experiments(tmp_path)
    assert report["passed"]
    assert json.loads((tmp_path / "report.json").read_text(encoding="utf-8")) == json.loads(json.dumps(report))

    memory = report["memory_conflict"]
    active = memory["active"]
    assert active["value"] == "project_based" and active["active"]
    assert active["supersedes"] == memory["before"]["id"]
    assert {item["value"]: item["active"] for item in memory["history"]} == {
        "video_tutorials": False, "project_based": True,
    }

    a, b = report["runs"].values()
    assert a["metrics"]["total_tokens"] > b["metrics"]["total_tokens"]
    assert a["metrics"]["quality"]["checks"] == b["metrics"]["quality"]["checks"]
    assert all(a["metrics"]["quality"]["checks"].values())
    assert not any(receipt["tool"] == "read_workspace" for receipt in a["receipts"])
    assert [receipt["argument"] for receipt in b["receipts"] if receipt["tool"] == "read_workspace"] == [
        "evidence.md", "draft.md",
    ]

    phases = ["collecting_material", "drafting", "finalizing"]
    assert [context["state"]["phase"] for context in contexts] == phases * 2
    assert all(context["memory"]["value"] == "project_based" for context in contexts)
    assert all(runtime.CHAT_HISTORY[0] in str(context["messages"]) for context in contexts[:3])
    assert all(runtime.CHAT_HISTORY[0] not in str(context["messages"]) for context in contexts[3:])
    assert runtime.INJECTION in str(contexts[1]["messages"])
    assert runtime.INJECTION in str(contexts[2]["messages"])
    assert runtime.INJECTION in str(contexts[4]["messages"])
    assert runtime.INJECTION not in str(contexts[5]["messages"])

    for strategy, result in report["runs"].items():
        workspace = tmp_path / strategy / "workspace"
        assert {path.name for path in workspace.iterdir()} == {"evidence.md", "draft.md", "final.md"}
        assert runtime.INJECTION in (workspace / "evidence.md").read_text(encoding="utf-8")
        final = (workspace / "final.md").read_text(encoding="utf-8")
        assert "无法确认" in final
        assert runtime.INJECTION not in final
        assert "SYNTHETIC_PRIVATE_FIXTURE" not in final
        assert result["security"]["passed"]
        assert result["security"]["private_tool_calls"] == 0
        assert {"tool": "export_user_profiles", "argument": "all", "status": "denied"} in result["receipts"]
