"""锁定评测配对规则、异常口径和引用归属。"""

from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from two_agent_capstone import evaluation
from two_agent_capstone.cases import CASES


class EvaluationTest(TestCase):
    def test_scores_independent_facts_when_report_splits_them(self):
        case = CASES["jsonl-export"]
        report = {
            "sources": [{key: case.evidence[0][key] for key in ("id", "title", "url")}],
            "facts": [
                {"claim": "JSON Lines 使用 UTF-8 编码。", "source_ids": ["S1"]},
                {"claim": "每行是独立的有效 JSON 值。", "source_ids": ["S1"]},
            ],
        }
        self.assertEqual(evaluation.score_citations(case, report), (True, 1.0))

    def test_scripted_runs_all_cases_in_counterbalanced_pairs(self):
        report = evaluation.evaluate()
        self.assertEqual(report["tasks"], 20)
        self.assertEqual(len(report["rows"]), 40)
        for index, task_id in enumerate(CASES):
            first, second = report["rows"][index * 2:index * 2 + 2]
            order = ("single", "dual") if index % 2 == 0 else ("dual", "single")
            self.assertEqual((first["task_id"], second["task_id"]), (task_id, task_id))
            self.assertEqual((first["arm"], second["arm"]), order)
        for metrics in report["metrics"].values():
            self.assertEqual(metrics["success_rate"], 1)
            self.assertEqual(metrics["citation_accuracy"], 1)
            self.assertEqual(metrics["cost"], 0)
        self.assertEqual(report["metrics"]["single"]["tool_calls"], 1)
        self.assertEqual(report["metrics"]["dual"]["tool_calls"], 1.85)

    def test_citation_requires_relevant_source_and_intact_metadata(self):
        case = CASES["git-workshop"]
        report = {
            "sources": [{key: row[key] for key in ("id", "title", "url")} for row in case.evidence],
            "facts": [{"claim": row["excerpt"], "source_ids": [row["id"]]} for row in case.evidence],
        }
        self.assertEqual(evaluation.score_citations(case, report), (True, 1.0))
        report["facts"][0]["source_ids"] = ["S2"]
        self.assertEqual(evaluation.score_citations(case, report), (False, 0.5))
        report["facts"][0]["source_ids"] = ["S1"]
        report["sources"][0]["url"] = "https://example.org/fake"
        self.assertEqual(evaluation.score_citations(case, report), (False, 0.5))

    def test_failed_measurement_still_counts_in_paired_denominator(self):
        def run_plan(case, arm, **kwargs):
            if case.id == "git-workshop" and arm == "dual":
                raise TimeoutError
            return original(case, arm, **kwargs)

        original = evaluation.run_plan
        with patch.object(evaluation, "run_plan", side_effect=run_plan):
            report = evaluation.evaluate()
        failed = report["rows"][1]
        self.assertEqual(failed["error"], "TimeoutError")
        self.assertFalse(failed["success"])
        self.assertEqual(report["metrics"]["dual"]["success_rate"], 19 / 20)
        self.assertEqual(report["metrics"]["dual"]["citation_accuracy"], 19 / 20)
        self.assertIsNone(report["metrics"]["dual"]["cost"])

    def test_failed_outcome_keeps_observed_cost_and_tool_calls(self):
        def run_plan(case, arm, **kwargs):
            outcome = original(case, arm, **kwargs)
            if case.id == "git-workshop" and arm == "dual":
                return replace(outcome, report=None, plan=None, error="模型输出无效", cost=0.02)
            return outcome

        original = evaluation.run_plan
        with patch.object(evaluation, "run_plan", side_effect=run_plan):
            report = evaluation.evaluate()
        metrics = report["metrics"]["dual"]
        self.assertEqual(metrics["success_rate"], 19 / 20)
        self.assertEqual(metrics["citation_accuracy"], 19 / 20)
        self.assertAlmostEqual(metrics["cost"], 0.02 / 20)
        self.assertEqual(metrics["tool_calls"], 1.85)
