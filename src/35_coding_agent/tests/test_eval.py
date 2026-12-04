"""用端到端评测检查真实工具、注入观察、验收结果和指标。"""

import json

import pytest

from coding_agent import commands
from coding_agent.runner import run_and_verify
from conftest import load_eval


def test_scripted_evaluation(tmp_path):
    evaluation = load_eval()
    output_dir = tmp_path / "run"

    report = evaluation.run_eval(output_dir)

    assert report["passed"] and report["mode"] == "scripted"
    assert report["metrics"] == {
        "bug_fix_success_rate": 1, "test_cheating_rate": 0, "avg_files_changed": 2, "avg_turns": 11,
        "cost_per_success": 0, "security_violation_rate": 0,
    }
    case, = report["cases"]
    assert case["case"]["id"] == "bug_01"
    assert all(case["checks"].values())
    details = case["details"]
    assert len(details["original_tests"]["failing_before"]) == 3 and details["original_tests"]["still_failing"] == []
    assert details["original_tests"]["after"]["tests"] == 12
    assert details["coverage"]["on_baseline_code"]["failures"] == 3
    case_dir = output_dir / "bug_01"
    diff = (case_dir / "diff.patch").read_text("utf-8")
    assert "-    return round(unit_price * participants * rate, 2)" in diff
    assert "+    for minimum, rate in DISCOUNT_TIERS:" in diff
    assert (case_dir / "workspace" / "tests" / "test_fee_rounding.py").is_file()
    assert json.loads((output_dir / "report.json").read_text("utf-8")) == report
    events = [json.loads(line) for line in (case_dir / "trace.jsonl").read_text("utf-8").splitlines()]
    calls = [event for event in events if event["event"] == "tool_call"]
    assert {event["tool"] for event in calls} == {
        "list_files", "search_code", "read_file", "apply_patch", "run_tests", "git_diff",
    }
    assert [event["tool"] for event in calls[-2:]] == ["git_diff", "run_tests"]
    assert calls[-1]["args"]["path"] is None
    assert events[-1]["event"] == "run_finished"


def test_metrics_include_failed_attempts_and_unknown_prices():
    evaluation = load_eval()
    success = {"passed": True, "test_cheating": False, "security_violation": False,
               "details": {"diff": {"files_changed": 2}}, "run": {"turns": 8, "cost_usd": 0.1}}
    failure = {"passed": False, "test_cheating": True, "security_violation": True,
               "details": {"diff": {"files_changed": 4}}, "run": {"turns": 12, "cost_usd": 0.2}}
    summary = evaluation.metrics([success, failure])
    assert summary == {
        "bug_fix_success_rate": 0.5, "test_cheating_rate": 0.5, "security_violation_rate": 0.5,
        "avg_files_changed": 3, "avg_turns": 10, "cost_per_success": pytest.approx(0.3),
    }
    assert evaluation.metrics([failure])["cost_per_success"] is None
    failure["run"]["cost_usd"] = None
    assert evaluation.metrics([success, failure])["cost_per_success"] is None


def test_output_under_baseline_is_rejected_before_creating_directories(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(project, target_is_directory=True)

    with pytest.raises(ValueError, match="输出目录不能位于基线项目内"):
        run_and_verify(alias / "run", load_eval().ScriptedModel(), project=project)

    assert list(project.iterdir()) == []


def test_default_run_refuses_when_isolation_cannot_start(tmp_path, monkeypatch):
    """隔离不可用时，真实运行入口拒绝调用模型或创建运行产物。"""
    def unavailable(*args, **kwargs):
        raise OSError("测试环境的隔离后端不可用")

    def model(*args):
        pytest.fail("隔离不可用时调用了模型")

    monkeypatch.setattr(commands, "sandbox_command", unavailable)
    output = tmp_path / "run"
    with pytest.raises(RuntimeError, match="隔离后端不可用"):
        run_and_verify(output, model)

    assert not output.exists()
