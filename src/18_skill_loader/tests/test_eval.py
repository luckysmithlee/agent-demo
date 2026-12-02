"""验证技能级触发计数、独立的任务评分和额外 token 开销。"""

import importlib.util
import re
from pathlib import Path

import pytest

import skill_loader
from skill_loader import Skill

path = Path(__file__).resolve().parents[1] / "evals" / "run_eval.py"
spec = importlib.util.spec_from_file_location("skill_loader_eval", path)
evaluation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluation)


def test_library_entries_have_maintenance_records():
    """检查索引、当前版本的维护记录和实际评测用例能相互对应。"""
    cases = {case["id"]: case for case in evaluation.load_cases(evaluation.CASES)}
    package_root = Path(skill_loader.__file__).resolve().parent
    for entry in skill_loader.SKILL_INDEX:
        skill = skill_loader.load_skill(package_root / entry["path"])
        prefix, header, body = skill.instructions.split("---\n", 2)
        assert prefix == ""
        metadata = dict(line.split(": ", 1) for line in header.splitlines())
        assert metadata["name"] == skill.name == entry["name"]
        assert metadata["description"] == entry["description"]
        assert metadata["owner"].strip()
        assert re.fullmatch(r"\d+\.\d+\.\d+", metadata["version"])

        changelog, test_cases = body.split("## 变更记录\n", 1)[1].split("## 测试用例\n", 1)
        assert f'`{metadata["version"]}`' in changelog
        positive_id, negative_id = f"{skill.name}-positive", f"{skill.name}-negative"
        assert f"`{positive_id}`" in test_cases and f"`{negative_id}`" in test_cases
        assert cases[positive_id]["expected_skill"] == skill.name
        assert cases[negative_id]["expected_skill"] is None


def test_curated_cases_follow_expected_routes():
    report = evaluation.run_eval(evaluation.load_cases(evaluation.CASES))
    mismatches = [case["id"] for case in report["cases"] if not case["route_passed"]]
    assert mismatches == []


def test_wrong_skill_counts_as_false_positive_and_false_negative(monkeypatch):
    cases = [
        {
            "id": "event",
            "request": "策划一次 100 人的分享会",
            "expected_skill": "event-planning",
            "expected_sections": ["议程"],
            "expected_facts": ["100"],
        },
        {
            "id": "tcp",
            "request": "解释什么是 TCP",
            "expected_skill": None,
            "expected_sections": [],
            "expected_facts": ["TCP", "可靠"],
        },
    ]
    wrong_skill = Skill("technical-writing", Path("technical-writing"), "撰写技术文章。")
    monkeypatch.setattr(
        evaluation.skill_loader,
        "load_for_request",
        lambda request: wrong_skill if request == cases[0]["request"] else None,
    )
    report = evaluation.run_eval(cases, {"event": "## 议程\n为 100 人安排分享和问答。"})

    assert report["trigger_counts"] == {"tp": 0, "fp": 1, "fn": 1}
    assert report["trigger_precision"] == report["trigger_recall"] == 0
    assert report["task_cases"] == 2
    assert report["task_success"] == 0.5
    assert report["cases"][0]["task_check"]["passed"]
    assert not report["cases"][1]["task_check"]["answer_present"]
    assert report["cases"][1]["extra_input_tokens"] == 0
    assert report["extra_token_cost"]["total"] == report["cases"][0]["extra_input_tokens"] > 0
    assert not report["passed"]


def test_no_triggers_and_no_model_answers(monkeypatch):
    case = {
        "id": "tcp",
        "request": "解释什么是 TCP",
        "expected_skill": None,
        "expected_sections": [],
        "expected_facts": ["TCP", "可靠"],
    }
    monkeypatch.setattr(evaluation.skill_loader, "load_for_request", lambda request: None)

    report = evaluation.run_eval([case])

    assert report["trigger_precision"] == report["trigger_recall"] == 0
    assert report["task_success"] is report["cases"][0]["task_check"] is None
    assert report["extra_token_cost"]["mean"] == 0
    assert report["passed"]
    assert evaluation.run_eval([case], {"tcp": "tcp 提供可靠传输。"})["task_success"] == 1
    with pytest.raises(ValueError, match="未知用例 ID"):
        evaluation.run_eval([case], {"unknown": "多出的回答"})


def test_task_grade_requires_real_headings_and_body():
    case = {"expected_sections": ["议程", "待确认"], "expected_facts": ["100"]}
    answer = "```markdown\n### 议程\n预计 100 人。\n```\n### 待确认\n---\n### 其他\n待补信息。"

    assert evaluation.grade_answer(case, answer) == {
        "passed": False,
        "missing_sections": ["议程", "待确认"],
        "missing_facts": [],
    }
    assert not evaluation.grade_answer(case, "### 议程\n说明。\n### 待确认\n待定。\n### 100")["passed"]
    assert evaluation.grade_answer(case, "## 议程\n预计 100 人。\n### 待确认 ###\n还要确认场地。")["passed"]


def test_grade_accepts_nested_markdown_and_fact_aliases():
    case = {"expected_sections": ["正文"], "expected_facts": ["动态规划|DP"]}
    assert evaluation.grade_answer(case, "### 正文\n#### 例题\n用 dp 建模。")["passed"]
