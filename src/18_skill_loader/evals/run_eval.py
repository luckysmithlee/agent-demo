"""用固定场景评估 Skill 路由、任务输出和额外输入开销。"""

import argparse
import json
import re
from pathlib import Path

import skill_loader

CASES = Path(__file__).with_name("cases.jsonl")
TOKEN_UNIT = "估算输入 token（连续 ASCII 字母、数字或下划线每 4 字符向上取整，其他非空白字符各记 1）"
_TOKEN_PART = re.compile(r"[A-Za-z0-9_]+|[^\s]")
_HEADING = re.compile(r" {0,3}(#{1,6})[ \t]+(\S.*?)(?:[ \t]+#+)?[ \t]*")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


def load_cases(path: Path) -> list[dict]:
    """读取 JSONL，校验用例 ID、预期 Skill 和输出评分条目。"""
    cases = []
    ids = set()
    skill_names = {entry["name"] for entry in skill_loader.SKILL_INDEX}
    for line_number, line in enumerate(path.read_text(encoding="utf-8").split("\n"), 1):
        if not line.strip():
            continue
        try:
            case = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path.name} 第 {line_number} 行不是有效的 JSON") from exc
        if (
            not isinstance(case, dict)
            or set(case) != {"id", "request", "expected_skill", "expected_sections", "expected_facts"}
            or not all(isinstance(case[key], str) and case[key].strip() for key in ("id", "request"))
            or case["id"] in ids
            or (
                case["expected_skill"] is not None
                and (not isinstance(case["expected_skill"], str) or case["expected_skill"] not in skill_names)
            )
            or not all(
                isinstance(case[key], list)
                and all(isinstance(item, str) and item.strip() for item in case[key])
                for key in ("expected_sections", "expected_facts")
            )
        ):
            raise ValueError(f"{path.name} 第 {line_number} 行的用例字段无效或 ID 重复")
        ids.add(case["id"])
        cases.append(case)
    if not cases:
        raise ValueError(f"{path.name} 中没有用例")
    return cases


def build_prompt(request: str, skill: skill_loader.Skill | None = None) -> str:
    """组装可直接提交给模型的输入，保留无 Skill 的比较基线。"""
    baseline = f"请用 Markdown 完成请求。若已提供 Skill，按其输出格式撰写。\n\n用户请求\n{request}"
    if skill is None:
        return baseline
    return f"本轮 Skill 指令\n{skill.instructions}\n\n{baseline}"


def estimate_tokens(text: str) -> int:
    """用固定规则估算输入开销，便于离线比较。"""
    return sum((len(part) + 3) // 4 for part in _TOKEN_PART.findall(text))


def grade_answer(case: dict, answer: str) -> dict:
    """检查预期标题下是否有正文，以及正文是否保留任务所需的事实。"""
    expected_sections = case["expected_sections"]
    sections_with_body = set()
    body = []
    section = None
    section_level = 0
    fence = None
    for line in answer.splitlines():
        marker = _FENCE.match(line)
        if marker and fence is None:
            fence = marker[1]
            continue
        if fence is not None and marker and marker[1].startswith(fence) and not marker[2].strip():
            fence = None
            continue
        # 围栏内的示例可以提供正文证据，但不能充当输出标题。
        heading = _HEADING.fullmatch(line) if fence is None else None
        if heading:
            marks, title = heading.groups()
            if title in expected_sections:
                section, section_level = title, len(marks)
            elif len(marks) <= section_level:
                section, section_level = None, 0
        elif re.search(r"\w", line):
            if section is not None:
                sections_with_body.add(section)
            body.append(line)
    content = "\n".join(body).casefold()
    missing_sections = [title for title in expected_sections if title not in sections_with_body]
    # 同一事实可用竖线列出术语别名，如“动态规划|DP”。
    missing_facts = [
        fact
        for fact in case["expected_facts"]
        if not any(term and term.casefold() in content for term in map(str.strip, fact.split("|")))
    ]
    return {
        "passed": not (missing_sections or missing_facts),
        "missing_sections": missing_sections,
        "missing_facts": missing_facts,
    }


def run_eval(cases: list[dict], answers: dict[str, str] | None = None) -> dict:
    """比较预期与实际 Skill，独立评估已提交的任务回答。"""
    scored_ids = {case["id"] for case in cases if case["expected_sections"] or case["expected_facts"]}
    if answers is not None:
        unknown = answers.keys() - {case["id"] for case in cases}
        if unknown:
            raise ValueError(f"回答包含未知用例 ID：{', '.join(sorted(unknown))}")

    results = []
    tp = fp = fn = total_tokens = successful_tasks = 0
    for case in cases:
        case_id = case["id"]
        request = case["request"]
        expected = case["expected_skill"]
        skill = skill_loader.load_for_request(request)
        actual = skill.name if skill is not None else None
        route_passed = expected == actual
        # 错选一个 Skill 同时意味着多触发一个 Skill，并漏掉预期的 Skill。
        tp += route_passed and actual is not None
        fp += not route_passed and actual is not None
        fn += not route_passed and expected is not None

        extra_tokens = estimate_tokens(build_prompt(request, skill)) - estimate_tokens(build_prompt(request))
        total_tokens += extra_tokens
        task_check = None
        if answers is not None and case_id in scored_ids:
            task_check = grade_answer(case, answers.get(case_id, ""))
            task_check["answer_present"] = case_id in answers
            successful_tasks += task_check["passed"]
        results.append({
            "id": case_id,
            "request": request,
            "expected_skill": expected,
            "actual_skill": actual,
            "route_passed": route_passed,
            "extra_input_tokens": extra_tokens,
            "task_check": task_check,
        })

    # 触发精确率以实际触发数为分母，召回率以预期触发数为分母。分母为零时记 0。
    task_success = successful_tasks / len(scored_ids) if answers is not None and scored_ids else None
    return {
        "passed": fp == fn == 0 and (task_success is None or task_success == 1),
        "trigger_precision": tp / (tp + fp) if tp + fp else 0.0,
        "trigger_recall": tp / (tp + fn) if tp + fn else 0.0,
        "trigger_counts": {"tp": tp, "fp": fp, "fn": fn},
        "task_success": task_success,
        "task_cases": len(scored_ids),
        "successful_tasks": successful_tasks if answers is not None else None,
        "extra_token_cost": {
            "total": total_tokens,
            "mean": total_tokens / len(cases) if cases else 0.0,
            "unit": TOKEN_UNIT,
        },
        "cases": results,
    }


def main() -> int:
    """打印 JSON 报告或待执行的模型输入。"""
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prompts", action="store_true", help="导出有输出评分条目的模型输入")
    mode.add_argument("--answers", type=Path, help="按用例 ID 保存任务回答的 JSON 文件")
    args = parser.parse_args()
    try:
        cases = load_cases(CASES)
        if args.prompts:
            prompts = {
                case["id"]: build_prompt(case["request"], skill_loader.load_for_request(case["request"]))
                for case in cases
                if case["expected_sections"] or case["expected_facts"]
            }
            print(json.dumps(prompts, ensure_ascii=False, indent=2))
            return 0

        answers = None
        if args.answers is not None:
            answers = json.loads(args.answers.read_text(encoding="utf-8"))
            if not isinstance(answers, dict) or not all(isinstance(answer, str) for answer in answers.values()):
                raise ValueError("回答文件必须是用例 ID 到 Markdown 文本的 JSON 对象")
        result = run_eval(cases, answers)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
