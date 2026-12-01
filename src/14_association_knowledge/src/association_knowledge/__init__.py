"""加载协会资料，并在调用检索前按可信用户身份筛选可见章节。"""

import json
import unicodedata
from dataclasses import dataclass
from datetime import date
from importlib.resources import files
from pathlib import Path

from .retrieval import METHODS, rank

UNKNOWN = "不知道。当前可访问的资料没有足够证据。"
_CATEGORIES = {"charter", "activity_policy", "retrospective", "tech_talk", "project_standard"}
_USER_GROUPS = {
    "member": {"member"},
    "organizer": {"member", "organizer"},
    "maintainer": {"member", "maintainer"},
    "board": {"member", "board"},
}
_AUDIENCES = {"public", "member", "organizer", "maintainer", "board"}


@dataclass(frozen=True)
class Citation:
    """引用包含文档元数据、语料文件行号及文档内章节或页码。"""

    document_id: str
    title: str
    category: str
    date: str
    owner: str
    audience: tuple[str, ...]
    source: str
    line: int
    locator: str


@dataclass(frozen=True)
class SearchHit:
    """一条通过访问检查的原文及其检索得分。"""

    citation: Citation
    text: str
    score: float


@dataclass(frozen=True)
class Answer:
    """回答中的 [n] 对应 citations 中第 n 项。"""

    text: str
    citations: tuple[Citation, ...] = ()


@dataclass(frozen=True)
class _Section:
    citation: Citation
    text: str
    questions: tuple[str, ...]

    @property
    def searchable(self) -> str:
        return "\n".join((self.citation.title, self.citation.locator, *self.questions, self.text))


def _question_key(question: str) -> str:
    """统一全角字符、大小写和空白，保留能改变问题含义的正文。"""
    return " ".join(unicodedata.normalize("NFKC", question).casefold().split()).rstrip(" ?!。")


def _required_text(row: dict, field: str) -> str:
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 必须是非空文本")
    return value


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    # 拒绝重复键，避免后一个 audience 静默覆盖原权限。
    row = {}
    for key, value in pairs:
        if key in row:
            raise ValueError(f"JSON 对象键重复：{key}")
        row[key] = value
    return row


def _load_sections(directory) -> tuple[_Section, ...]:
    """读取 JSONL 文档；无效元数据会连同文件名和行号报错。"""
    sections = []
    document_ids = set()
    for source in sorted(directory.iterdir(), key=lambda path: path.name):
        if not source.is_file() or not source.name.endswith(".jsonl"):
            continue
        with source.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line, object_pairs_hook=_unique_object)
                    if not isinstance(row, dict):
                        raise ValueError("文档必须是 JSON 对象")
                    document_id = _required_text(row, "id")
                    if document_id in document_ids:
                        raise ValueError("文档 ID 重复")
                    document_ids.add(document_id)
                    title = _required_text(row, "title")
                    category = _required_text(row, "category")
                    if category not in _CATEGORIES:
                        raise ValueError("文档类别无效")
                    published = _required_text(row, "date")
                    if date.fromisoformat(published).isoformat() != published:
                        raise ValueError("date 必须是 YYYY-MM-DD")
                    owner = _required_text(row, "owner")
                    audience = row.get("audience")
                    if not isinstance(audience, list) or not audience or any(
                        not isinstance(group, str) or group not in _AUDIENCES for group in audience
                    ):
                        raise ValueError("audience 必须包含有效的访问组")
                    entries = row.get("sections")
                    if not isinstance(entries, list) or not entries:
                        raise ValueError("sections 必须包含至少一节")
                    locators = set()
                    for entry in entries:
                        if not isinstance(entry, dict):
                            raise ValueError("章节必须是 JSON 对象")
                        locator = _required_text(entry, "locator")
                        if locator in locators:
                            raise ValueError("同一文档中的章节定位重复")
                        locators.add(locator)
                        questions = entry.get("questions")
                        if not isinstance(questions, list) or not questions or any(
                            not isinstance(question, str) or not _question_key(question)
                            for question in questions
                        ):
                            raise ValueError("questions 必须包含可由章节原文回答的问题")
                        citation = Citation(
                            document_id, title, category, published, owner, tuple(audience),
                            source.name, line_number, locator,
                        )
                        sections.append(_Section(citation, _required_text(entry, "text"), tuple(questions)))
                except ValueError as error:
                    raise ValueError(f"{source.name}:{line_number} {error}") from error
    return tuple(sections)


class KnowledgeBase:
    """提供离线检索与原文问答。user_id 由可信调用方提供，未知身份仅可访问公开资料。"""

    def __init__(self, corpus_dir: Path | None = None):
        directory = files(__package__).joinpath("data") if corpus_dir is None else corpus_dir
        self._sections = _load_sections(directory)

    def _ranked(self, question: str, user_id: str, method: str) -> list[tuple[_Section, float]]:
        # 先过滤再计算语料统计量，隐藏文档也不会改变可见结果的排序和得分。
        groups = _USER_GROUPS.get(user_id, set()) | {"public"}
        visible = [section for section in self._sections if groups.intersection(section.citation.audience)]
        return [(visible[index], score) for index, score in rank(
            question, [section.searchable for section in visible], method,
        )]

    def search(
        self, question: str, *, user_id: str = "guest", method: str = "bm25", top_k: int = 3,
    ) -> tuple[SearchHit, ...]:
        """返回前 top_k 条可见章节。无匹配或 top_k 非正数时返回空结果。"""
        ranked = self._ranked(question, user_id, method)
        return tuple(SearchHit(section.citation, section.text, score) for section, score in ranked[:max(0, top_k)])

    def answer(self, question: str, *, user_id: str = "guest", method: str = "bm25") -> Answer:
        """只有问题命中文档登记的证据问法时，才引用原文作答。"""
        question_key = _question_key(question)
        evidence = {}
        # 相似度只负责找候选，避免把同主题但不回答该问题的章节当作证据。
        for section, _ in self._ranked(question, user_id, method):
            if any(_question_key(alias) == question_key for alias in section.questions):
                evidence.setdefault(section.text, section.citation)
        if not evidence:
            return Answer(UNKNOWN)
        if len(evidence) > 1:
            excerpts = "\n".join(f"{text} [{index}]" for index, text in enumerate(evidence, start=1))
            return Answer(f"不知道。可访问资料有不同表述。\n{excerpts}", tuple(evidence.values()))
        text, citation = next(iter(evidence.items()))
        return Answer(f"{text} [1]", (citation,))
