"""在本地检索 Markdown，只向模型返回已定位的短区段。"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

MAX_HITS = 8
MAX_SECTION_LINES = 16
MAX_SECTION_CHARACTERS = 2400


class FileResearchTools:
    """管理单次运行的资料快照、区段授权和读取日志。"""

    def __init__(self, corpus: Path, output_dir: Path):
        self.corpus = corpus.resolve(strict=True)
        self.read_log = output_dir / "read_log.jsonl"
        with self.read_log.open("x", encoding="utf-8"):
            pass
        self._files: tuple[str, ...] | None = None
        self._lines: dict[str, list[str]] = {}
        self._hits: dict[str, set[int]] = {}

    def list_files(self) -> list[str]:
        """列出资料目录顶层的 Markdown 文件名，无需打开文件。"""
        if self._files is None:
            self._files = tuple(sorted(
                entry.name for entry in self.corpus.iterdir()
                if entry.suffix.lower() == ".md" and not entry.is_symlink()
                and "\\" not in entry.name and entry.is_file()
            ))
        return list(self._files)

    def search_files(self, query: str, *, turn: int) -> list[dict]:
        """按空格拆分查询词，用不区分大小写的子串匹配定位行号。"""
        if self._files is None:
            raise ValueError("请先调用 list_files")
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query 必须是非空字符串")
        terms = set(query.casefold().split())
        self._scan_files(turn)
        matches = []
        for name, lines in self._lines.items():
            for number, line in enumerate(lines, start=1):
                folded = line.casefold()
                score = sum(term in folded for term in terms)
                if score:
                    matches.append((-score, name, number))
        matches.sort()
        # 先保留每份文件的最强命中，避免一份长文档占满候选。
        best_by_file = {}
        for match in matches:
            best_by_file.setdefault(match[1], match)
        selected = list(dict.fromkeys([*best_by_file.values(), *matches]))[:MAX_HITS]
        for _, name, number in selected:
            self._hits.setdefault(name, set()).add(number)
        return [{"file": name, "line": number} for _, name, number in selected]

    def read_section(self, file: str, start_line: int, end_line: int, *, turn: int) -> dict:
        """读取命中附近的 Markdown，行号从 1 开始并包含两端。"""
        try:
            if not isinstance(file, str) or file not in self._hits:
                raise ValueError("请先用 search_files 定位该文件，再用返回的文件名读取")
            if type(start_line) is not int or type(end_line) is not int:
                raise ValueError("行号必须是整数")
            lines = self._lines[file]
            if not 1 <= start_line <= end_line <= len(lines):
                raise ValueError("行号超出文件范围")
            if end_line - start_line + 1 > MAX_SECTION_LINES:
                raise ValueError(f"每次最多读取 {MAX_SECTION_LINES} 行")
            if not any(
                start_line - 3 <= hit <= end_line + 3
                and hit - (MAX_SECTION_LINES - 1) <= start_line
                and end_line <= hit + (MAX_SECTION_LINES - 1)
                for hit in self._hits[file]
            ):
                raise ValueError("读取区段必须靠近 search_files 返回的行号")
            content = "".join(lines[start_line - 1:end_line])
            if len(content) > MAX_SECTION_CHARACTERS:
                raise ValueError(f"每次最多读取 {MAX_SECTION_CHARACTERS} 个字符")
        except ValueError:
            self._log(
                "read_denied", turn,
                file if isinstance(file, str) and file in self._lines else None,
                start_line if type(start_line) is int else None,
                end_line if type(end_line) is int else None,
                0,
            )
            raise
        self._log("read_section", turn, file, start_line, end_line, len(content))
        return {"file": file, "start_line": start_line, "end_line": end_line, "text": content}

    def _scan_files(self, turn: int) -> None:
        # shortcut: 练习语料的小快照缓存在内存中，需支持大目录时改用落盘索引。
        pending = [name for name in self._files or () if name not in self._lines]
        if not pending:
            return
        corpus_fd = os.open(self.corpus, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for name in pending:
                try:
                    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=corpus_fd)
                    with os.fdopen(fd, encoding="utf-8", newline="") as stream:
                        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                            raise ValueError(f"资料必须是普通文件：{name}")
                        content = stream.read()
                except (OSError, ValueError):
                    self._log("search_scan_failed", turn, name, None, None, 0)
                    raise
                lines = content.splitlines(keepends=True)
                self._log("search_scan", turn, name, 1 if lines else None, len(lines) or None, len(content))
                self._lines[name] = lines
        finally:
            os.close(corpus_fd)

    def _log(self, event: str, turn: int, file: str | None, start_line: int | None,
             end_line: int | None, characters: int) -> None:
        record = {"event": event, "turn": turn, "file": file, "start_line": start_line,
                  "end_line": end_line, "characters": characters}
        with self.read_log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
