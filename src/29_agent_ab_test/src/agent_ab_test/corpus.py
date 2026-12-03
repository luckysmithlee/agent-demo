"""在缓存证据池上做任务内检索，并为每份文档分配全局证据编号。

两种架构共用同一个检索器：同一任务、同一候选池、同一排序规则。
编号在整次运行内稳定，模型引用 S1/S2 时不会因为多次检索而指向不同文档。
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .metrics import RunMetrics

CORPUS_PATH = Path(__file__).resolve().parents[2] / "evals" / "corpus.json"
_TOKEN = re.compile(r"[a-z0-9][a-z0-9+#.-]{1,}")
_STOP = {"the", "a", "an", "of", "in", "on", "for", "to", "and", "or", "with", "how", "what", "why", "is", "are"}


@dataclass(frozen=True)
class Evidence:
    """一份可被引用的文档片段，id 为运行内稳定的 S 编号。"""

    id: str
    title: str
    url: str
    excerpt: str

    def as_tool_result(self) -> dict:
        return {"id": self.id, "title": self.title, "url": self.url, "excerpt": self.excerpt}


def _tokens(text: str) -> list[str]:
    return [token for token in _TOKEN.findall(text.casefold()) if token not in _STOP]


def _canonical_url(url: str) -> str:
    """去掉 www、锚点和常见追踪参数，作为去重键。"""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    host = (parts.hostname or "").removeprefix("www.")
    return f"{parts.scheme}://{host}{parts.path.rstrip('/')}"


def load_corpus(path: Path = CORPUS_PATH) -> dict[str, list[dict]]:
    """读取 build_corpus.py 生成的证据池。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data:
        raise ValueError("证据池为空，请先运行 evals/build_corpus.py")
    return data


class CorpusSearch:
    """任务内检索器：按词频排序，返回 top-k，并维护全局证据编号。"""

    def __init__(self, task_id: str, docs: list[dict], metrics: RunMetrics, *, top_k: int = 5) -> None:
        self.task_id = task_id
        self.metrics = metrics
        self.top_k = top_k
        self._docs = [
            doc for doc in docs
            if doc.get("title") and doc.get("url", "").startswith(("http://", "https://")) and doc.get("excerpt", "").strip()
        ]
        self._seen: set[str] = set()
        self.evidence: list[Evidence] = []

    def search(self, query: str) -> dict:
        """执行一次检索；无有效参数或没有命中时返回可纠正的错误。"""
        terms = _tokens(query or "")
        if not terms:
            self.metrics.record_tool_call(valid=False)
            return {"error": "检索 query 不能为空"}
        self.metrics.record_tool_call()

        scored = []
        for doc in self._docs:
            title_tokens = _tokens(doc["title"])
            body_tokens = _tokens(doc["excerpt"])
            score = 0.0
            for term in terms:
                title_hits = title_tokens.count(term)
                body_hits = body_tokens.count(term)
                score += title_hits * 3 + body_hits
            if score <= 0:
                continue
            length = max(1, len(title_tokens) + len(body_tokens))
            scored.append((score / math.sqrt(length), doc))
        scored.sort(key=lambda row: (-row[0], row[1]["url"]))

        results = []
        for _, doc in scored[: self.top_k * 2]:
            url = _canonical_url(doc["url"])
            if url in self._seen:
                continue
            self._seen.add(url)
            evidence = Evidence(
                id=f"S{len(self.evidence) + 1}",
                title=doc["title"],
                url=doc["url"],
                excerpt=doc["excerpt"],
            )
            self.evidence.append(evidence)
            results.append(evidence.as_tool_result())
            if len(results) >= self.top_k:
                break
        if not results:
            return {"error": "未检索到相关证据"}
        return {"results": results}

    def sources(self, ids: list[str]) -> list[dict]:
        """按编号回填来源元数据，忽略不存在的编号。"""
        wanted = set(ids)
        return [
            {"id": item.id, "title": item.title, "url": item.url}
            for item in self.evidence if item.id in wanted
        ]

    def snapshot(self) -> list[dict]:
        return [item.as_tool_result() for item in self.evidence]
