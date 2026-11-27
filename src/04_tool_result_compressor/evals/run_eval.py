"""用本地工具输出验收通用截断与测试日志摘要。"""

import json
from pathlib import Path

from tool_result_compressor import compact_test_output, compress_tool_result

CASES_PATH = Path(__file__).with_name("compression_cases.jsonl")


def run_eval(path: Path = CASES_PATH) -> dict:
    """逐字段对照完整预期，文本参数错误作为可验收的结果。"""
    results = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        case = json.loads(line)
        if case["kind"] == "text":
            try:
                actual = {"output": compress_tool_result(**case["input"])}
            except ValueError as exc:
                actual = {"error": type(exc).__name__}
        elif case["kind"] == "test-log":
            actual = compact_test_output(**case["input"])
        else:
            raise ValueError(f"未知评测类型：{case['kind']!r}")

        expected = case["expected"]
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
