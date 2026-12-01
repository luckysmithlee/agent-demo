"""为本地知识库提供可解释的词项检索。"""

import re
from collections.abc import Iterable

from .chunking import Chunk

_TOKEN = re.compile(r"[a-z0-9]+|[\u3400-\u9fff]+")


def _terms(text: str) -> set[str]:
    """按空白和标点识别英文词，并用相邻两字表示连续中文。"""
    terms = set()
    for token in _TOKEN.findall(text.casefold()):
        if token.isascii() or len(token) == 1:
            terms.add(token)
        else:
            terms.update(token[index : index + 2] for index in range(len(token) - 1))
    return terms


def retrieve(query: str, chunks: Iterable[Chunk], *, top_k: int = 3) -> list[Chunk]:
    """按词项重合度取前 top_k 个片段，同分时保留输入顺序。"""
    query_terms = _terms(query)
    if not query_terms or top_k <= 0:
        return []

    scored = []
    for chunk in chunks:
        # 标题和 FAQ 的原问题更能反映片段主题，因此词项命中权重加倍。
        score = 2 * len(query_terms & _terms(chunk.label)) + len(query_terms & _terms(chunk.text))
        if score:
            scored.append((score, chunk))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [chunk for _, chunk in scored[:top_k]]
