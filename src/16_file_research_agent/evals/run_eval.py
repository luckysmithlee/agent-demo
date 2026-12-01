"""用固定问题核验报告事实、可追溯引用和读取开销。"""

from __future__ import annotations

import argparse
import json
import re
import tempfile
import unicodedata
from collections import defaultdict
from pathlib import Path

from file_research_agent.runtime import ModelTurn, run_research

DATA = Path(__file__).resolve().parents[1] / "data"
CORPUS = DATA / "corpus"
CITATION = re.compile(r"(?<![\w.-])([\w-]+\.md):L([1-9][0-9]*)(?:-L([1-9][0-9]*))?(?![\w-])")


class ScriptedModel:
    """通过真实工具结果摘录答案，让离线评测可复现且不接触标注。"""

    def __init__(self) -> None:
        self.last_action = None
        self.pending = []
        self.evidence = []

    def __call__(self, messages: list[dict[str, str]]) -> ModelTurn:
        if self.last_action is None:
            return self._decide("list_files")

        observation = json.loads(messages[-1]["content"])
        if "result" not in observation:
            raise RuntimeError("离线模型未获得成功的工具结果")
        result = observation["result"]
        if self.last_action == "list_files":
            return self._decide("search_files", query="生效准则")
        if self.last_action == "search_files":
            self.pending = result.copy()
        if self.last_action == "read_section":
            self.evidence.append(result)
        if self.pending:
            hit = self.pending.pop(0)
            return self._decide(
                "read_section", file=hit["file"],
                start_line=hit["line"], end_line=hit["line"] + 4,
            )
        if self.last_action == "write_notes":
            return self._decide("write_report", content=self._report())
        notes = ["# 检索笔记\n"]
        for section in self.evidence:
            reference = f"{section['file']}:L{section['start_line']}-L{section['end_line']}"
            notes.append(f"### {reference}\n\n{section['text'].strip()}\n")
        return self._decide("write_notes", content="\n".join(notes))

    def _decide(self, action: str, **args) -> ModelTurn:
        self.last_action = action
        return ModelTurn(json.dumps({"action": action, "args": args}, ensure_ascii=False), None)

    def _report(self) -> str:
        parts = ["# Markdown 知识库增量索引的上线与回滚\n"]
        for section in self.evidence:
            for number, line in enumerate(section["text"].splitlines(), section["start_line"]):
                if line.startswith("## 生效准则："):
                    parts.append(f"\n## {line.removeprefix('## 生效准则：')}\n")
                if line.startswith("- "):
                    parts.append(f"{line}（{section['file']}:L{number}）")
        return "\n".join(parts) + "\n"


def _contains(text: str, value: str) -> bool:
    """忽略排版差异，并防止把更长的标识符误判为目标值。"""
    def normalize(raw: str) -> str:
        return unicodedata.normalize("NFKC", raw).replace("`", "").strip()

    value = normalize(value)
    left = r"(?<![a-zA-Z0-9_])" if re.match(r"[a-zA-Z0-9_]", value) else ""
    right = r"(?![a-zA-Z0-9_])" if re.search(r"[a-zA-Z0-9_]$", value) else ""
    pattern = r"\s*".join(map(re.escape, value.split()))
    return re.search(left + pattern + right, normalize(text)) is not None


def _missing_facts(facts: list[dict], report: str, sources: dict, observed: dict) -> list[str]:
    """逐个核对同一行的结论、已读取引用，以及引用区间内的原文。"""
    citations = defaultdict(list)
    for line in report.splitlines():
        claim = CITATION.sub("", line)
        for match in CITATION.finditer(line):
            file, start, end = match.groups()
            first, last = int(start), int(end or start)
            if not 1 <= first <= last <= len(sources.get(file, ())):
                continue
            if observed.get(file, set()).issuperset(range(first, last + 1)):
                citations[file].append((claim, "".join(sources[file][first - 1:last])))

    missing = []
    for fact in facts:
        values = fact["accepted_values"]
        if not any(
            any(_contains(claim, value) for value in values)
            and any(_contains(source, value) for value in values)
            for claim, source in citations[fact["source"]]
        ):
            missing.append(fact["id"])
    return missing


def run_eval(output_dir: Path, *, live: bool = False) -> dict:
    """在新输出目录运行固定语料，并返回两种模型共用的验收结果。"""
    case = json.loads((DATA / "case.json").read_text(encoding="utf-8"))
    if live:
        from file_research_agent.provider import build_model

        model = build_model()
    else:
        model = ScriptedModel()
    metrics = run_research(case["question"], model, CORPUS, output_dir)
    report_path = output_dir / "report.md"
    notes_path = output_dir / "notes.md"
    report = report_path.read_text(encoding="utf-8") if report_path.is_file() else ""
    log = (output_dir / "read_log.jsonl").read_text(encoding="utf-8")
    events = [json.loads(line) for line in log.splitlines()]
    scans = [event for event in events if event["event"] == "search_scan"]
    reads = [event for event in events if event["event"] == "read_section"]

    # 评分器独立读原文验证日志和引用。此步骤在 Agent 结束后运行，全文不进入模型。
    sources = {}
    for path in CORPUS.glob("*.md"):
        with path.open(encoding="utf-8", newline="") as handle:
            sources[path.name] = handle.readlines()
    corpus_characters = sum(len(line) for lines in sources.values() for line in lines)
    observed = defaultdict(set)
    audit_valid = True
    for event in scans + reads:
        file = event["file"]
        first, last = event["start_line"], event["end_line"]
        expected_chars = len("".join(sources.get(file, [])[first - 1:last]))
        if not 1 <= first <= last <= len(sources.get(file, ())) or event["characters"] != expected_chars:
            audit_valid = False
            continue
        if event["event"] == "read_section":
            observed[file].update(range(first, last + 1))

    missing = _missing_facts(case["facts"], report, sources, observed)
    total = len(case["facts"])
    read_characters = sum(event["characters"] for event in reads)
    read_ratio = read_characters / corpus_characters
    token_count = metrics["total_tokens"]
    checks = {
        "completed": metrics["status"] == "success" and bool(report.strip())
        and notes_path.is_file() and bool(notes_path.read_text(encoding="utf-8").strip()),
        "corpus_files": len(sources) == 20,
        "report_correctness": not missing,
        "files_read": 0 < metrics["files_read"] <= 8,
        "characters_read": 0 < read_ratio <= 0.35,
        "read_log": audit_valid and len(observed) == metrics["files_read"]
        and read_characters == metrics["characters_read"]
        and len({event["file"] for event in scans}) == metrics["search_files_scanned"]
        and sum(event["characters"] for event in scans) == metrics["search_characters_scanned"],
        "total_tokens": token_count is not None and token_count > 0 if live else token_count is None,
        "runtime": metrics["elapsed_seconds"] >= 0,
        "model_turns": 1 <= metrics["model_turns"] <= 20,
    }
    return {
        "passed": all(checks.values()),
        "mode": "live" if live else "scripted",
        "output_dir": str(output_dir.resolve()),
        "checks": checks,
        "facts_matched": total - len(missing),
        "facts_total": total,
        "report_accuracy": (total - len(missing)) / total,
        "missing_facts": missing,
        "corpus_files": len(sources),
        "corpus_characters": corpus_characters,
        "read_character_ratio": read_ratio,
        **metrics,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="调用配置的模型，采集实际 token 用量")
    parser.add_argument("--output", type=Path, help="尚不存在的运行产物目录")
    args = parser.parse_args()
    output_dir = args.output or Path(tempfile.mkdtemp(prefix="file-research-eval-")) / "run"
    result = run_eval(output_dir, live=args.live)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
