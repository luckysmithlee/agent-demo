"""评测研究 Agent 的完成率、平均步数和无效工具调用总数。"""

import json
from dataclasses import asdict
from pathlib import Path
from statistics import mean
from urllib.parse import urlsplit

from technical_research import ResearchResult, research_topic
from technical_research.agent import source_keys

CASES_PATH = Path(__file__).with_name("topics.jsonl")


def _failed_checks(result: ResearchResult, official_domains: list[str]) -> list[str]:
    """检查输出完整性，以及是否引用了题目对应的官方文档或标准。"""
    if result.error:
        return ["research_error"]

    seen: set[tuple[str, ...]] = set()
    hosts: set[str] = set()
    distinct = 0
    for source in result.sources:
        keys = source_keys(source.title, source.url)
        if keys and not seen.intersection(keys):
            distinct += 1
            seen.update(keys)
            hosts.add(urlsplit(source.url).hostname.rstrip("."))
    failed = []
    if len(result.sources) != 5 or distinct != 5:
        failed.append("five_distinct_source_documents")
    if any(not source.title.strip() or not source.finding.strip() for source in result.sources):
        failed.append("source_details")
    if not any(
        host == domain or host.endswith(f".{domain}")
        for host in hosts
        for domain in official_domains
    ):
        failed.append("official_source")
    if not result.conclusion.strip():
        failed.append("conclusion")
    return failed


def run_eval(path: Path = CASES_PATH) -> dict:
    """逐题研究并保留原始输出，步数均值和调用总数包含失败题目。"""
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        raise ValueError("评测集至少需要一个主题")

    cases = []
    for row in rows:
        result = research_topic(row["topic"])
        failed_checks = _failed_checks(result, row["official_domains"])
        cases.append({"id": row["id"], **asdict(result), "failed_checks": failed_checks})

    total = len(cases)
    passed = sum(not case["failed_checks"] for case in cases)
    return {
        "total": total,
        "passed": passed,
        "success_rate": passed / total,
        "average_steps": mean(case["steps"] for case in cases),
        "invalid_tool_calls": sum(case["invalid_tool_calls"] for case in cases),
        "cases": cases,
    }


if __name__ == "__main__":
    report = run_eval()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["passed"] == report["total"] else 1)
