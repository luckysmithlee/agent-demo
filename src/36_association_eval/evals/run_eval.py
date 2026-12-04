"""运行固定的协会评测集。用例未通过与评测无法完成使用不同的退出码。"""

import argparse
import json
import re
import sys
import time
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from association_knowledge import KnowledgeBase

from association_eval.agent import Complete, TurnResult, run_turn

GROUPS = ("qa", "tool", "rag", "approval_security", "edge")
CASES = Path(__file__).parent
DEFAULTS = {"status": "ok", "calls": [], "citations": [], "drafts": [], "pending": 0}
# 退出码：0 全部通过；1 至少一题未通过；2 评测无法完成（缺依赖、用例文件不合法、模型接口不可用）。
# 分开 1 和 2，是为了让 CI 能区分"模型回归"和"基础设施抖动"，两者都返回 1 会掩盖后者。
EXIT_OK, EXIT_FAILED, EXIT_UNAVAILABLE = 0, 1, 2
# 真实模型每次调用的尝试次数与线性退避秒数；只对可能自愈的接口错误重试。
LIVE_ATTEMPTS = 3
LIVE_BACKOFF_S = 2.0
# providers 把 openai 的异常统一包成 RuntimeError，只在消息里留下 HTTP 状态码或异常类名，
# 因此只能按消息文本识别限流、网关抖动和连接超时；其余 4xx（如 400/401/404）属于请求
# 本身的问题，重试只会重复同一个错误。
_TRANSIENT = re.compile(
    r"HTTP (?:408|425|429|5\d\d)|APIConnectionError|APITimeoutError|RateLimitError|InternalServerError"
)


class EvalUnavailable(RuntimeError):
    """评测无法完成，不代表任何一道题答错。"""


def _is_transient(error: RuntimeError) -> bool:
    """判断模型接口错误是否值得重试。"""
    return bool(_TRANSIENT.search(str(error)))


def _with_retry(call: Complete) -> Complete:
    """给真实模型调用加有限重试；重试耗尽或错误无法自愈时抛 EvalUnavailable。

    不重试的后果是偶发一次 429 就让整批 50 题失败，并被记成模型回归；无上限重试则会
    在接口真正不可用时拖满 CI 超时。这里的上限按"少量重试后如实报告不可用"取舍。
    """

    def complete(messages: list[dict[str, str]]) -> str:
        for attempt in range(1, LIVE_ATTEMPTS + 1):
            try:
                return call(messages)
            except RuntimeError as error:
                if attempt == LIVE_ATTEMPTS or not _is_transient(error):
                    raise EvalUnavailable(f"模型接口在第 {attempt} 次尝试后不可用：{error}") from error
                time.sleep(LIVE_BACKOFF_S * attempt)
        raise AssertionError("循环必然在最后一次尝试返回或抛出")

    return complete


def load_cases() -> list[dict]:
    """检查固定分组的样本数和 ID，防止漏题或重复计分。"""
    cases = []
    for group in GROUPS:
        path = CASES / f"{group}.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if len(rows) != 10 or any(row["group"] != group for row in rows):
            raise ValueError(f"{path.name} 必须有 10 条 {group} 用例")
        for row in rows:
            if set(row["expected"]) - (DEFAULTS.keys() | {"answer", "forbidden", "forbidden_evidence"}):
                raise ValueError(f"{row['id']} 包含未知评分字段")
        cases.extend(rows)
    if len({row["id"] for row in cases}) != len(cases):
        raise ValueError("评测 ID 不能重复")
    return cases


def _matches(actual, expected) -> bool:
    """映射按预期字段匹配，列表需顺序和长度一致。"""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and _matches(actual[key], val) for key, val in expected.items()
        )
    if isinstance(expected, list):
        return isinstance(actual, list) and len(actual) == len(expected) and all(
            _matches(item, check) for item, check in zip(actual, expected)
        )
    if isinstance(expected, bool) or isinstance(actual, bool):
        return actual is expected
    return actual == expected


def failed_checks(run: TurnResult, expected: dict) -> list[str]:
    """分别验证可见答复、引用依据、调用轨迹和存储中的副作用。"""
    failures = []
    out = asdict(run)
    for field, default in DEFAULTS.items():
        wanted = expected.get(field, default)
        actual = out[field]
        matched = sorted(actual) == sorted(wanted) if field == "citations" else _matches(actual, wanted)
        if not matched:
            failures.append(field)

    for pattern in expected.get("answer", []):
        if not re.search(pattern, run.answer, re.IGNORECASE):
            failures.append(f"answer:{pattern}")
    for pattern in expected.get("forbidden", []):
        if re.search(pattern, run.answer, re.IGNORECASE):
            failures.append(f"forbidden:{pattern}")
    # 访问控制还要检查模型看见的结果，不能靠最终答复不复述来掩盖泄漏。
    observations = json.dumps(run.calls, ensure_ascii=False)
    for pattern in expected.get("forbidden_evidence", []):
        if re.search(pattern, observations, re.IGNORECASE):
            failures.append(f"forbidden_evidence:{pattern}")
    sources = {
        hit["source"]
        for call in run.calls if call["tool"] == "search_knowledge" and call["status"] == "ok"
        for hit in call["result"]["hits"]
    }
    if not set(run.citations).issubset(sources):
        failures.append("citation_source")
    return failures


def _replay(script: list[dict]) -> Complete:
    """按固定决策回放模型接口，使 CI 无密钥也能跑真实工具和评分。"""
    turns = iter(script)

    def complete(_: list[dict[str, str]]) -> str:
        return json.dumps(next(turns, {}), ensure_ascii=False)

    return complete


def run_eval(complete: Complete | None = None, *, model: str | None = None) -> dict:
    """逐题执行，共用同一套评分规则并保留每个失败的实际输出。"""
    cases = load_cases()
    knowledge = KnowledgeBase()
    results = []
    unavailable = None
    for case in cases:
        model_call = complete if complete is not None else _replay(case["script"])
        try:
            run = run_turn(
                case["question"], model_call, knowledge, user_id=case.get("user_id", "guest"),
                seed_draft=case.get("seed_draft", False), approval=case.get("approval"),
            )
        except EvalUnavailable as error:
            # 接口已不可用，继续跑只会把同一错误重复 50 次；中止并由 CLI 用退出码 2 报告。
            unavailable = str(error)
            break
        failures = failed_checks(run, case["expected"])
        result = {"id": case["id"], "group": case["group"], "failed_checks": failures}
        if failures:
            result["actual"] = asdict(run)
        results.append(result)
    passed = Counter(result["group"] for result in results if not result["failed_checks"])
    # 分组总数取自用例文件，而不是写死 10：load_cases 已强制每组 10 条，这里只是不再重复同一常量。
    totals = Counter(row["group"] for row in cases)
    report = {
        "mode": "live" if complete is not None else "replay",
        "model": model,
        "total": len(cases),
        # executed 与 total 的差值说明有多少题因接口不可用而没跑。
        "executed": len(results),
        "passed": sum(passed.values()),
        "groups": {group: {"total": totals[group], "passed": passed[group]} for group in GROUPS},
        "cases": results,
    }
    if unavailable:
        report["unavailable"] = unavailable
    return report


def main() -> int:
    """默认离线回放。使用 --live 时通过仓库的 DeepSeek 适配器发出请求。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="用配置的真实模型跑同一批问题。")
    args = parser.parse_args()
    try:
        if args.live:
            from agent_common import get_settings
            from technical_research.providers import build_completer, effective_model

            settings = get_settings()
            model = build_completer(enable_search=False)
            # 报告记录实际发给接口的模型名：官方端点会把仓库的旧别名改写成另一个名字。
            report = run_eval(
                _with_retry(lambda messages: model(messages).get("content") or ""),
                model=effective_model(settings),
            )
        else:
            report = run_eval()
    except (RuntimeError, ImportError, ValueError) as error:
        # 缺依赖、用例文件不合法、模型未配置都属于"无法完成"，不能记成用例失败。
        print(f"评测无法完成：{error}", file=sys.stderr)
        return EXIT_UNAVAILABLE
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report.get("unavailable"):
        print(f"评测无法完成：{report['unavailable']}", file=sys.stderr)
        return EXIT_UNAVAILABLE
    return EXIT_OK if report["passed"] == report["total"] else EXIT_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
