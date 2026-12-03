"""按第 18 课的路由选择本实战的 Skill，并评测触发结果。"""

import json
from collections.abc import Sequence
from pathlib import Path

from skill_loader import Skill, load_skill, select_skill


TRIGGER_CASES = (
    ("帮我策划一次 100 人分享会", True),
    ("请筹备下周的协会迎新活动", True),
    ("评审这次协会活动的方案", True),
    ("Organize a meetup for 25 people", True),
    ("解释归并排序", False),
    ("活动和例会有什么区别", False),
    ("润色一篇关于协会活动的技术文章", False),
    ("请根据录音整理会议纪要", False),
)


def load_event_skill(request: str) -> Skill | None:
    """唯一命中活动策划时读取本课程的指令，缺少指令文件时抛出文件异常。"""
    entry = select_skill(request)
    if entry is None or entry["name"] != "event-planning":
        return None

    module = Path(__file__).resolve()
    # wheel 将资源安装到包内，源码检出中保留独立的 Skill 目录供读者查看。
    installed = module.parent / entry["path"]
    root = installed if installed.is_dir() else module.parents[2] / entry["path"]
    return load_skill(root)


def evaluate_triggers(cases: Sequence[tuple[str, bool]] = TRIGGER_CASES) -> dict:
    """精确率以实际触发数为分母，召回率以应触发数为分母；分母为零时记 0。"""
    results = [
        {"request": request, "expected": expected, "triggered": load_event_skill(request) is not None}
        for request, expected in cases
    ]
    tp = sum(case["expected"] and case["triggered"] for case in results)
    fp = sum(not case["expected"] and case["triggered"] for case in results)
    fn = sum(case["expected"] and not case["triggered"] for case in results)
    return {
        "cases": results,
        "trigger_counts": {"tp": tp, "fp": fp, "fn": fn, "tn": len(results) - tp - fp - fn},
        "trigger_precision": tp / (tp + fp) if tp + fp else 0.0,
        "trigger_recall": tp / (tp + fn) if tp + fn else 0.0,
    }


if __name__ == "__main__":
    print(json.dumps(evaluate_triggers(), ensure_ascii=False, indent=2))
