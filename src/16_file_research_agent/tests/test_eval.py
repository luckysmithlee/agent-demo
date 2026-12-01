"""固定语料验收，同时检查报告评分对错误引用的处理。"""

import importlib.util
from pathlib import Path

path = Path(__file__).resolve().parents[1] / "evals" / "run_eval.py"
spec = importlib.util.spec_from_file_location("file_research_eval", path)
evaluation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluation)


def test_scripted_evaluation(tmp_path):
    output_dir = tmp_path / "run"
    report = evaluation.run_eval(output_dir)
    assert report["passed"]
    assert report["facts_matched"] == report["facts_total"] == 8
    assert report["files_read"] == 6
    assert report["search_files_scanned"] == report["corpus_files"] == 20
    assert report["report_accuracy"] == 1.0
    assert report["total_tokens"] is None
    assert report["model_turns"] == 10


def test_report_fact_requires_observed_source_and_exact_identifier():
    facts = [{"id": "rollback-target", "source": "runbook.md", "accepted_values": ["index_v1"]}]
    sources = {"runbook.md": ["样例\n", "回滚 `index_v1`。\n", "复盘\n"]}
    score = evaluation._missing_facts
    assert score(facts, "切回 `index_v1`（runbook.md:L2）", sources, {"runbook.md": {2}}) == []
    assert score(facts, "切回 `index_v1`（runbook.md:L2）", sources, {}) == ["rollback-target"]
    assert score(facts, "切回 `index_v1`（runbook.md:L3）", sources, {"runbook.md": {2, 3}}) == ["rollback-target"]
    assert score(facts, "切回 `index_v10`（runbook.md:L2）", sources, {"runbook.md": {2}}) == ["rollback-target"]
