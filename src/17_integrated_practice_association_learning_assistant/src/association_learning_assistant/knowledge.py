"""加载本地协会资料，并把每个检索结果定位到原文。"""

import json
import unicodedata
from dataclasses import dataclass
from importlib.resources import files

UNKNOWN = "无法确认：现有协会资料没有足够证据。"


@dataclass(frozen=True)
class Citation:
    """三个字段共同标明文档、章节和具体分块。"""

    document_id: str
    section: str
    chunk_id: str

    def __post_init__(self) -> None:
        for value in (self.document_id, self.section, self.chunk_id):
            if not value.strip() or value.splitlines() != [value] or any(char in value for char in "[]|"):
                raise ValueError("引用字段必须是非空的单行文本，且不能包含引用分隔符")

    def render(self) -> str:
        """生成可在 Markdown 中展示并回查的引用。"""
        return f"[document_id={self.document_id} | section={self.section} | chunk_id={self.chunk_id}]"


@dataclass(frozen=True)
class Chunk:
    """检索到的原文及其位置，text 始终是非可信文档内容。"""

    citation: Citation
    text: str

    def __post_init__(self) -> None:
        # 一行只表示一个分块，避免正文在工作区中伪造另一条证据。
        if not self.text.strip() or self.text.splitlines() != [self.text]:
            raise ValueError("分块原文必须是非空的单行文本")


def _query_key(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).casefold().split()).rstrip("。.!?")


class KnowledgeBase:
    """按语料声明的查询别名检索，并按完整引用回查原文。"""

    def __init__(self) -> None:
        self._chunks: dict[Citation, Chunk] = {}
        self._queries: dict[str, list[Chunk]] = {}
        materials = files(__package__).joinpath("materials")
        for source in sorted(materials.iterdir(), key=lambda path: path.name):
            if not source.name.endswith(".json"):
                continue
            document_id = source.name.removesuffix(".json")
            for row in json.loads(source.read_text(encoding="utf-8")):
                citation = Citation(document_id, row["section"], row["chunk_id"])
                if citation in self._chunks:
                    raise ValueError(f"重复的知识库引用：{citation.render()}")
                chunk = Chunk(citation, row["text"])
                self._chunks[citation] = chunk
                for query in dict.fromkeys(map(_query_key, row["queries"])):
                    self._queries.setdefault(query, []).append(chunk)

    def search(self, query: str) -> list[Chunk]:
        """返回命中固定查询别名的全部分块，未命中时返回空列表。"""
        # shortcut: 仅规范化并匹配资料中配置的查询别名，开放式问答需要升级检索方式。
        return list(self._queries.get(_query_key(query), ()))

    def resolve(self, citation: Citation) -> Chunk | None:
        """只有文档、章节和分块都匹配时才返回对应原文。"""
        return self._chunks.get(citation)
