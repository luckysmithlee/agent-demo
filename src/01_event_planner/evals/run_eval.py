"""用本地场地证据验收策划草案的预算、选址和审批边界。"""

import json
from pathlib import Path

from event_planner import Venue, plan_meetup

CASES_PATH = Path(__file__).with_name("event_cases.jsonl")


def run_eval(path: Path = CASES_PATH) -> dict:
    """比较 JSONL 样本的预期与实际草案，报告不匹配的字段。"""
    results = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        case = json.loads(line)
        venues = [Venue(**venue) for venue in case["venues"]]
        plan = plan_meetup(case["event_time"], venues)
        candidates = plan["场地候选"]
        costs = plan["预算明细（元）"]
        actual = {
            "event_time": plan["时间"],
            "attendance": plan["预计人数"],
            "budget_limit_yuan": plan["预算上限（元）"],
            "candidate_evidence": [
                {
                    "name": candidate["场地"],
                    "capacity": candidate["容量"],
                    "fee_yuan": candidate["场地费（元）"],
                    "available": candidate["档期可用"],
                    "source": candidate["依据"],
                }
                for candidate in candidates
            ],
            "candidate_statuses": [candidate["判断"] for candidate in candidates],
            "candidate_totals_yuan": [candidate["预计总额（元）"] for candidate in candidates],
            "selected_venue": plan["拟选场地"],
            "budget_breakdown": costs,
            "missing_draft_sections": [
                section for section in ("主题", "议程", "分工", "风险") if not plan.get(section)
            ],
            "publish_approval": plan["发布审批"],
            "proposed_actions": plan["拟提交审批的操作"],
        }
        expected = case["expected"].copy()
        selected_fee = expected.pop("selected_fee_yuan")
        expected |= {
            "event_time": case["event_time"],
            "attendance": 100,
            "budget_limit_yuan": 2500,
            "candidate_evidence": case["venues"],
            "budget_breakdown": {
                "茶歇": 600,
                "物料": 200,
                "应急预留": 300,
                "场地": selected_fee,
            },
            "missing_draft_sections": [],
        }
        failed_fields = [
            field for field in actual | expected
            if field not in actual or field not in expected or actual[field] != expected[field]
        ]
        results.append({"id": case["id"], "failed_fields": failed_fields})

    if not results:
        raise ValueError("评测集至少需要一个案例")
    return {
        "total": len(results),
        "passed": sum(not case["failed_fields"] for case in results),
        "cases": results,
    }


if __name__ == "__main__":
    report = run_eval()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["passed"] == report["total"] else 1)
