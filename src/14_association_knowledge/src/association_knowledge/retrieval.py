"""用两种可解释的离线方法对可见资料排序。"""

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Iterator, Sequence

METHODS = ("bm25", "tfidf")
_BLOCK = re.compile(r"[a-z0-9]+|[\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U000323af]+")


def _terms(text: str, *, characters: bool) -> Iterator[str]:
    """BM25 保留完整英文词和中文双字，TF-IDF 使用双字与三字片段。"""
    for block in _BLOCK.findall(unicodedata.normalize("NFKC", text).casefold()):
        if len(block) == 1 or (not characters and block.isascii()):
            yield block
            continue
        sizes = (2, 3) if characters else (2,)
        for size in sizes:
            for start in range(len(block) - size + 1):
                yield block[start : start + size]


def _bm25(
    query: Counter[str], documents: list[Counter[str]], frequency: Counter[str]
) -> Iterator[float]:
    """计算 BM25 分值，以平均文档长度调节长文本中的词频收益。"""
    total = len(documents)
    lengths = [sum(document.values()) for document in documents]
    average = sum(lengths) / total
    k1, b = 1.2, 0.75
    weights = {
        term: math.log1p((total - frequency[term] + 0.5) / (frequency[term] + 0.5))
        for term in query
        if term in frequency
    }
    for document, length in zip(documents, lengths):
        normalizer = k1 * (1 - b + b * length / average)
        yield sum(
            weight * document[term] * (k1 + 1) / (document[term] + normalizer)
            for term, weight in weights.items()
            if term in document
        )


def _tfidf(
    query: Counter[str], documents: list[Counter[str]], frequency: Counter[str]
) -> Iterator[float]:
    """对平滑 TF-IDF 向量取余弦相似度，词表外查询词也计入查询范数。"""
    total = len(documents)
    idf = {term: 1 + math.log((1 + total) / (1 + count)) for term, count in frequency.items()}
    unseen_idf = 1 + math.log(1 + total)
    query_weights = {term: count * idf.get(term, unseen_idf) for term, count in query.items()}
    query_norm = math.sqrt(sum(weight**2 for weight in query_weights.values()))
    for document in documents:
        document_weights = {term: count * idf[term] for term, count in document.items()}
        dot = sum(weight * document_weights.get(term, 0) for term, weight in query_weights.items())
        if dot:
            document_norm = math.sqrt(sum(weight**2 for weight in document_weights.values()))
            yield dot / (query_norm * document_norm)
        else:
            yield 0


def rank(query: str, candidates: Sequence[str], method: str) -> list[tuple[int, float]]:
    """返回正分候选的下标和分值，同分按输入顺序。调用方须先过滤权限。"""
    if method not in METHODS:
        raise ValueError(f"未知检索方法：{method}")
    characters = method == "tfidf"
    query_terms = Counter(_terms(query, characters=characters))
    if not query_terms:
        return []
    documents = [Counter(_terms(text, characters=characters)) for text in candidates]
    frequency = Counter(term for document in documents for term in document)
    if not frequency:
        return []
    score = _tfidf if characters else _bm25
    ranked = [(index, value) for index, value in enumerate(score(query_terms, documents, frequency)) if value > 0]
    return sorted(ranked, key=lambda item: -item[1])
