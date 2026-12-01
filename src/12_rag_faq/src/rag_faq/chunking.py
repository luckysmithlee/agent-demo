"""根据内容结构切分检索单元，并保留可引用的来源。"""

import ast
import csv
import re
from collections.abc import Iterable
from dataclasses import dataclass
from io import StringIO


@dataclass(frozen=True)
class Chunk:
    """一个检索单元，包含原始来源、可读定位和完整文本。"""

    kind: str
    source: str
    label: str
    text: str


def chunk_faq(pairs: Iterable[tuple[str, str]], *, source: str) -> list[Chunk]:
    """把有内容的问题和答案放进同一个块。空问题或空答案会报错。"""
    chunks = []
    for question, answer in pairs:
        if not question.strip() or not answer.strip():
            raise ValueError("FAQ 的问题和答案不能为空")
        chunks.append(Chunk("faq", source, question, f"Q: {question}\nA: {answer}"))
    return chunks


_ATX_HEADING = re.compile(r" {0,3}(#{1,6})(?:[ \t]+(.*))?")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")


def chunk_markdown(text: str, *, source: str) -> list[Chunk]:
    """按 Markdown 的 # 标题切分，保留父标题路径和非空前言。"""
    # shortcut: 仅识别 ATX 标题与顶层围栏，有完整 Markdown 方言需求时改用解析器。
    sections: list[tuple[str, list[str]]] = [("前言", [])]
    heading_path: list[tuple[int, str, str]] = []
    open_fence = ""
    for line in StringIO(text, newline=None):
        line = line.removesuffix("\n")
        fence = _FENCE.fullmatch(line)
        if open_fence:
            if fence and fence[1].startswith(open_fence) and not fence[2].strip():
                open_fence = ""
        elif fence and (fence[1].startswith("~") or "`" not in fence[2]):
            open_fence = fence[1]
        elif heading := _ATX_HEADING.fullmatch(line):
            level = len(heading[1])
            title = re.sub(r"(?:^|[ \t]+)#+[ \t]*$", "", heading[2] or "").strip()
            while heading_path and heading_path[-1][0] >= level:
                heading_path.pop()
            heading_path.append((level, title or heading[1], line))
            # 子节继承父标题，便于独立检索时理解同名小节。
            path = " > ".join(item[1] for item in heading_path)
            sections.append((path, [item[2] for item in heading_path]))
            continue
        sections[-1][1].append(line)

    return [
        Chunk("markdown", source, label, "\n".join(lines).strip("\n"))
        for label, lines in sections
        if any(line.strip() for line in lines)
    ]


def chunk_python(text: str, *, source: str) -> list[Chunk]:
    """按 Python 顶层函数和类切分，保留装饰器与类体。无效语法会报错。"""
    module = ast.parse(text, filename=source)
    lines = StringIO(text, newline="").readlines()
    chunks = []
    for node in module.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        start = node.lineno - 1
        if node.decorator_list:
            # AST 装饰器表达式可能从括号内的一行开始，需要回溯到 @。
            start = node.decorator_list[0].lineno - 1
            while not lines[start].lstrip(" \t\f").startswith("@"):
                start -= 1
        body = "".join(lines[start : node.end_lineno]).rstrip("\r\n")
        chunks.append(Chunk("python", source, node.name, body))
    return chunks


def chunk_csv(text: str, *, source: str) -> list[Chunk]:
    """按 CSV 逻辑记录分块，每块含一份表头。列数不符或格式无效时抛出 ValueError。"""
    chunks = []
    try:
        rows = (row for row in csv.reader(StringIO(text, newline=""), strict=True) if row)
        header = next(rows, None)
        if header is None:
            return chunks
        for number, row in enumerate(rows, start=1):
            if len(row) != len(header):
                raise ValueError(f"CSV 第 {number} 行数据的列数与表头不一致")
            # 交给 CSV 写入器处理引号和多行字段，使表头和单元格能原样读回。
            output = StringIO(newline="")
            csv.writer(output).writerows((header, row))
            record = output.getvalue().removesuffix("\r\n")
            chunks.append(Chunk("table", source, f"第 {number} 行", record))
    except csv.Error as error:
        raise ValueError(f"CSV 格式无效：{error}") from error
    return chunks
