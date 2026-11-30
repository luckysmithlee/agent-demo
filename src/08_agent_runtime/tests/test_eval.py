"""验收实验同时覆盖成功、故障反馈与预算限制。"""

import importlib.util
from pathlib import Path


def test_fault_experiments_and_metrics():
    path = Path(__file__).parents[1] / "evals" / "run_eval.py"
    spec = importlib.util.spec_from_file_location("runtime_eval", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    report = module.run_eval()
    assert report["passed"] == report["total"] == 6
    assert report["task_success_rate"] == 0.5
    assert report["loop_abort_count"] == 1
    assert report["invalid_schema_count"] == 1
    assert report["avg_turns"] > 0
    assert report["avg_tool_calls"] > 0
