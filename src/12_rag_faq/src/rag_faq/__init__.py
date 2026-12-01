"""按内容结构生成片段，并为 FAQ 问题检索证据。"""

from .chunking import Chunk, chunk_csv, chunk_faq, chunk_markdown, chunk_python
from .retrieval import retrieve

__all__ = ["Chunk", "chunk_csv", "chunk_faq", "chunk_markdown", "chunk_python", "retrieve"]
