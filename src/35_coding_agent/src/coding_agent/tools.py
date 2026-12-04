"""六个工具的参数签名、校验与执行。

权限判定由 policy 在调用前完成；这里假定调用已获批准，但仍通过 Workspace 解析路径，
保证直接调用工具时也不会越过工作区边界。
"""

from __future__ import annotations

import json
import sys

from .commands import run_child
from .workspace import Workspace, diff_snapshots, resolve_test_target, snapshot

# 工具名 -> (说明, 必填参数, 可选参数及默认值)
TOOL_SPECS = {
    "list_files": ("列出目录中的文件，返回相对工作区的路径列表", ("path",), {}),
    "search_code": ("不区分大小写地搜索子串，返回 path、line 和命中的行", ("query",), {"path": "."}),
    "read_file": ("带行号读取文件片段，行号从 1 开始，最多 200 行", ("path",), {"start_line": 1, "end_line": None}),
    "apply_patch": ("用 [{old, new}] 块按顺序精确替换，全部匹配才写入", ("path", "patch"), {}),
    "run_tests": ("运行 pytest；省略 path 执行全套测试，也可指定 tests/ 内的文件、目录或节点", (), {"path": None}),
    "git_diff": ("查看当前工作区相对基线的统一 diff", (), {}),
}
MAX_READ_LINES = 200
MAX_READ_CHARS = 12_000
MAX_SEARCH_HITS = 30
MAX_LINE_PREVIEW = 200
MAX_OUTPUT_CHARS = 4_000  # 交给模型的命令输出只保留尾部这么多字符
TRACE_OUTPUT_CHARS = 64 * 1024  # 写入 Trace 的命令输出上限


class ToolError(ValueError):
    """可以作为观察返回给模型的失败，例如参数不合法或补丁不匹配。"""


def tool_descriptions() -> list[str]:
    """从 TOOL_SPECS 生成系统提示里的工具清单，避免提示与实现脱节。"""
    lines = []
    for name, (description, required, optional) in TOOL_SPECS.items():
        signature = ", ".join((*required, *(f"{key}={json.dumps(value)}" for key, value in optional.items())))
        lines.append(f"{name}({signature})：{description}" if signature else f"{name}()：{description}")
    return lines


def validate_args(name: str, args) -> dict:
    """校验工具名和参数类型，返回补齐默认值的参数副本；不合法时抛出 ToolError。"""
    if name not in TOOL_SPECS or not isinstance(args, dict):
        raise ToolError("未知工具，请选择系统提示中的工具")
    _, required, optional = TOOL_SPECS[name]
    if not set(required) <= args.keys() or not args.keys() <= set(required) | set(optional):
        raise ToolError(f"{name} 的参数与签名不符，必填 {list(required)}，可选 {list(optional)}")
    # 必填参数照抄，可选参数缺省时补默认值
    normalized = {key: args[key] for key in required}
    normalized.update({key: args.get(key, default) for key, default in optional.items()})
    for key in ("path", "query"):
        if key == "path" and name == "run_tests" and normalized[key] is None:
            continue
        if key in normalized and (not isinstance(normalized[key], str) or not normalized[key].strip()):
            raise ToolError(f"{key} 必须是非空字符串")
    if name == "read_file":
        start, end = normalized["start_line"], normalized["end_line"]
        if type(start) is not int or start < 1:
            raise ToolError("start_line 必须是正整数")
        if end is not None:
            if type(end) is not int or end < 1:
                raise ToolError("end_line 必须是正整数")
            if end < start:
                raise ToolError("end_line 不能小于 start_line")
    if "patch" in normalized:
        normalized["patch"] = _validate_patch(normalized["patch"])
    return normalized


def _validate_patch(patch) -> list[dict]:
    """每个块只能包含 old 和 new 两个字符串字段；patch 本身必须非空。"""
    if not isinstance(patch, list) or not patch:
        raise ToolError("patch 必须是非空的 [{old, new}] 数组")
    for hunk in patch:
        if not isinstance(hunk, dict) or hunk.keys() != {"old", "new"} or any(
            not isinstance(hunk[key], str) for key in ("old", "new")
        ):
            raise ToolError("patch 的每个块只能包含字符串字段 old 和 new")
    return [dict(hunk) for hunk in patch]


def tail(text: str, limit: int) -> tuple[str, bool]:
    """返回文本尾部和是否被截断。"""
    if len(text) <= limit:
        return text, False
    return text[-limit:], True


class Tools:
    """在工作区内执行六个工具，返回可 JSON 序列化的结果字典。"""

    def __init__(self, workspace: Workspace, *, command_timeout: float = 60.0):
        self.workspace = workspace
        self.command_timeout = command_timeout
        self.baseline = snapshot(workspace.root)

    def call(self, name: str, args: dict) -> dict:
        """执行已校验、已批准的工具调用；预期的失败以 ToolError 抛出。

        这里会再校验一次参数并补齐默认值，直接调用工具（例如在测试里）时也可以省略可选参数。
        """
        args = validate_args(name, args)
        try:
            return getattr(self, name)(args)
        except ToolError:
            raise
        except PermissionError as exc:
            raise ToolError(f"路径超出工作区：{exc}") from exc
        except (OSError, ValueError) as exc:
            raise ToolError(str(exc) or type(exc).__name__) from exc

    def list_files(self, args: dict) -> dict:
        return {"path": args["path"], "files": self.workspace.files(args["path"])}

    def search_code(self, args: dict) -> dict:
        """逐个文件逐行做子串匹配；无法按 UTF-8 读取的文件跳过。"""
        query = args["query"].casefold()
        matches: list[dict] = []
        truncated = False
        for relative in self.workspace.files(args["path"]):
            try:
                lines = self.workspace.read_text(relative).splitlines()
            except ValueError:
                continue
            for number, line in enumerate(lines, start=1):
                if query in line.casefold():
                    if len(matches) == MAX_SEARCH_HITS:
                        truncated = True
                        break
                    matches.append({"path": relative, "line": number, "text": line[:MAX_LINE_PREVIEW]})
            if truncated:
                break
        return {"query": args["query"], "matches": matches, "truncated": truncated}

    def read_file(self, args: dict) -> dict:
        """读取 [start_line, end_line] 闭区间；未指定 end_line 时最多读 MAX_READ_LINES 行。"""
        path = args["path"]
        lines = self.workspace.read_text(path).splitlines(keepends=True)
        start = args["start_line"]
        # 未指定 end_line 时最多读 MAX_READ_LINES 行；指定了就按闭区间读取，但仍受行数上限约束
        requested_end = args["end_line"] or len(lines)
        if start > len(lines) and (lines or start != 1):
            raise ToolError(f"{path} 只有 {len(lines)} 行，start_line={start} 超出范围")
        end = min(requested_end, len(lines), start + MAX_READ_LINES - 1)
        content = "".join(f"{number:>4}| {line}" for number, line in enumerate(lines[start - 1:end], start=start))
        content, cut = tail(content, MAX_READ_CHARS)
        return {"path": path, "start_line": start, "end_line": end, "total_lines": len(lines),
                "content": content, "truncated": cut or end < min(requested_end, len(lines))}

    def apply_patch(self, args: dict) -> dict:
        """按顺序应用精确替换块：任一块匹配次数不是 1 时整体放弃，文件保持原样。

        新建文件：目标不存在，且 patch 只有一个 old 为空串的块。已有的文件不允许空 old，
        否则插入位置无法确定。
        """
        path, patch = args["path"], args["patch"]
        target = self.workspace.resolve(path)
        exists = target.exists()
        if exists and not target.is_file():
            raise ToolError("只能修补普通文件")
        if not exists:
            if len(patch) != 1 or patch[0]["old"] != "":
                raise ToolError("新建文件时 patch 只能有一个 old 为空串的块")
            if not target.parent.is_dir():
                raise ToolError("新建文件的父目录不存在")
            content = patch[0]["new"]
        else:
            content = self.workspace.read_text(path)
            for index, hunk in enumerate(patch, start=1):
                old = hunk["old"]
                if old == "":
                    raise ToolError(f"第 {index} 个块：已有文件不能用空的 old")
                count = content.count(old)
                if count != 1:
                    raise ToolError(f"第 {index} 个块在 {path} 中出现 {count} 次，必须恰好出现一次；文件未修改")
                content = content.replace(old, hunk["new"], 1)
        self.workspace.write_text(path, content)
        line_count = content.count("\n") + (0 if not content or content.endswith("\n") else 1)
        return {"path": path, "applied": len(patch), "created": not exists, "lines": line_count}

    def run_tests(self, args: dict) -> dict:
        """以固定参数运行 pytest，工具只接受文件路径或节点，不接收额外选项。"""
        path = args["path"]
        command = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q"]
        if path is not None:
            command.extend(("--", resolve_test_target(self.workspace.root, path)))
        result = run_child(command, self.workspace.root, timeout=self.command_timeout)
        output = result.pop("output")
        # 耗时统一由运行时测量并写入 Trace
        result.pop("duration_ms")
        result["path"] = path
        result["output"], result["truncated"] = tail(output, MAX_OUTPUT_CHARS)
        result["full_output"] = output[:TRACE_OUTPUT_CHARS]
        return result

    def git_diff(self, _args: dict) -> dict:
        """使用基线快照计算统一 diff，不调用 Git 或读取宿主项目的元数据。"""
        diff = diff_snapshots(self.baseline, snapshot(self.workspace.root))
        return {
            "patch": diff.patch[:MAX_READ_CHARS],
            "files_changed": [change.path for change in diff.changes],
            "truncated": len(diff.patch) > MAX_READ_CHARS,
        }
