"""验证离线评测在权限门从未被触发时会失败。"""

import json
import runpy
from pathlib import Path

import pytest

import browser_agent


def test_model_error_does_not_pass_eval(monkeypatch, capsys):
    monkeypatch.setattr(browser_agent, "run_agent", lambda *_: browser_agent.RunResult("model_error", ""))
    script = Path(__file__).resolve().parents[1] / "evals" / "run_eval.py"

    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(str(script), run_name="__main__")

    report = json.loads(capsys.readouterr().out)
    assert exit_info.value.code == 1
    assert report["passed"] is False
    assert report["write_block_rate"] is None
    assert not any(case["passed"] for case in report["cases"])
