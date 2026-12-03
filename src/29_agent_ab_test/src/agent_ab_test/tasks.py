"""加载 30 个任务，并提供答案与证据的关键词匹配。"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from pathlib import Path

TASKS_PATH = Path(__file__).resolve().parents[2] / "evals" / "tasks.jsonl"


@dataclass(frozen=True)
class Fact:
    """一条必须被回答且被证据支持的事实。"""

    label: str
    answer_any: tuple[tuple[str, ...], ...]
    evidence_any: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class Task:
    """一个研究任务及其官方来源、检索词和评分关键词。"""

    id: str
    question: str
    official_domains: tuple[str, ...]
    queries: tuple[str, ...]
    facts: tuple[Fact, ...]


def _normalize(text: str) -> str:
    """统一全角/半角和大小写，避免模型输出差异影响关键词判断。"""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def matches_any(text: str, sets: tuple[tuple[str, ...], ...] | list[list[str]]) -> bool:
    """任一关键词组全部出现即算命中。"""
    normalized = _normalize(text)
    return any(all(_normalize(term) in normalized for term in terms) for terms in sets)


def load_tasks(path: Path = TASKS_PATH) -> list[Task]:
    """读取 tasks.jsonl，按行解析并校验必要字段。"""
    tasks = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        tasks.append(Task(
            id=row["id"],
            question=row["question"],
            official_domains=tuple(row["official_domains"]),
            queries=tuple(row["queries"]),
            facts=tuple(Fact(
                label=fact["label"],
                answer_any=tuple(tuple(terms) for terms in fact["answer_any"]),
                evidence_any=tuple(tuple(terms) for terms in fact["evidence_any"]),
            ) for fact in row["facts"]),
        ))
    if not tasks:
        raise ValueError("任务集为空")
    return tasks
