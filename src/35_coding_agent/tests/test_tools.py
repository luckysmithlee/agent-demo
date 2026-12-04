"""验证六个工具、隔离运行 pytest、超时和输出截断。"""

import pytest

from coding_agent.tools import (
    MAX_OUTPUT_CHARS,
    MAX_READ_CHARS,
    ToolError,
    Tools,
    tool_descriptions,
    validate_args,
)


def test_validate_args_applies_defaults_and_rejects_bad_shapes():
    assert validate_args("search_code", {"query": "round"}) == {"query": "round", "path": "."}
    assert validate_args("read_file", {"path": "a.py", "end_line": 5}) == {"path": "a.py", "start_line": 1, "end_line": 5}
    assert validate_args("read_file", {"path": "a.py", "end_line": None})["end_line"] is None
    rejected = [
        ("list_files", {"path": "a", "extra": 1}), ("unknown", {}),
        ("read_file", {"path": "a.py", "start_line": True}),
        ("read_file", {"path": "a.py", "start_line": None}),
        ("read_file", {"path": "a.py", "start_line": 5, "end_line": 2}),
        ("apply_patch", {"path": "a.py", "patch": [{"old": "a"}]}), ("apply_patch", {"path": "a.py", "patch": "a"}),
        ("apply_patch", {"path": "a.py", "patch": [{"old": "a", "new": 1}]}), ("run_tests", {"argv": ["pytest", "-k"]}),
        ("list_files", {"path": " "}), ("search_code", {"query": ""}),
        ("git_diff", {"path": "."}), ("run_tests", {"path": ["tests"]}),
    ]
    for name, args in rejected:
        with pytest.raises(ToolError):
            validate_args(name, args)
    descriptions = tool_descriptions()
    assert len(descriptions) == 6
    assert 'search_code(query, path=".")' in descriptions[1]
    assert "read_file(path, start_line=1, end_line=null)" in descriptions[2]
    assert validate_args("run_tests", {}) == {"path": None}


def test_list_search_and_read_tools(lab):
    workspace, _, _ = lab
    tools = Tools(workspace)
    cache = workspace.root / "app" / "__pycache__"
    cache.mkdir()
    (cache / "x.pyc").write_bytes(b"")

    assert "app/pricing.py" in tools.call("list_files", {"path": "."})["files"]
    assert all("__pycache__" not in name for name in workspace.files())
    result = tools.call("search_code", {"query": "TOTAL_FEE(", "path": "app"})
    assert [(hit["path"], hit["line"]) for hit in result["matches"]] == [("app/main.py", 45), ("app/pricing.py", 15)]
    assert result["truncated"] is False
    assert tools.call("search_code", {"query": "不存在的内容", "path": "."})["matches"] == []

    result = tools.call("read_file", {"path": "app/pricing.py", "start_line": 14, "end_line": 15})
    assert (result["start_line"], result["end_line"], result["total_lines"], result["truncated"]) == (14, 15, 17, False)
    assert result["content"] == (
        "  14| \n"
        "  15| def total_fee(unit_price: float, participants: int, rate: float) -> float:\n"
    )
    with pytest.raises(ToolError, match="只有 17 行"):
        tools.call("read_file", {"path": "app/pricing.py", "start_line": 18})
    with pytest.raises(ToolError, match="不是已存在的普通文件"):
        tools.call("read_file", {"path": "app"})

    # 超过 200 行：end_line 被上限截短，truncated 为 True
    workspace.write_text("tall.txt", "x" * 10 + "\n" + ("y" * 10 + "\n") * 300)
    result = tools.call("read_file", {"path": "tall.txt"})
    assert (result["end_line"], result["truncated"], result["total_lines"]) == (200, True, 301)
    # 单行超长：内容按字符预算截断
    workspace.write_text("wide.txt", "z" * 20_000)
    result = tools.call("read_file", {"path": "wide.txt"})
    assert (result["end_line"], result["truncated"]) == (1, True)
    assert len(result["content"]) <= MAX_READ_CHARS


def test_run_tests_runs_targeted_pytest_in_workspace_and_keeps_it_clean(lab):
    workspace, _, _ = lab
    tools = Tools(workspace)
    path = "tests/test_fees.py::test_group_discount_rounds_half_cent_up"

    result = tools.call("run_tests", {"path": path})

    assert (result["status"], result["exit_code"]) == ("ok", 1)
    assert "1 failed" in result["output"] and result["truncated"] is False
    assert result["full_output"] == result["output"] and result["path"] == path
    # 禁用 cacheprovider 和字节码写入后，工作区里没有留下任何缓存
    assert not (workspace.root / ".pytest_cache").exists()
    assert not list(workspace.root.rglob("__pycache__"))


def test_run_tests_reports_timeout_and_truncates_long_output(lab):
    workspace, _, _ = lab
    workspace.write_text("tests/test_hang.py", "import time\n\n\ndef test_hang():\n    time.sleep(30)\n")
    workspace.write_text("tests/test_noisy.py", "def test_noisy():\n    print('x' * 10_000)\n    assert False\n")
    tools = Tools(workspace, command_timeout=2)

    result = tools.call("run_tests", {"path": "tests/test_hang.py"})
    assert (result["status"], result["exit_code"]) == ("timeout", None)

    result = tools.call("run_tests", {"path": "tests/test_noisy.py"})
    assert (result["status"], result["exit_code"], result["truncated"]) == ("ok", 1, True)
    assert len(result["output"]) == MAX_OUTPUT_CHARS and len(result["full_output"]) > MAX_OUTPUT_CHARS


def test_git_diff_reports_snapshot_changes_without_git(tmp_path):
    from coding_agent.workspace import Workspace

    workspace = Workspace(tmp_path)
    workspace.write_text("calc.py", "before\n")
    tools = Tools(workspace)
    assert tools.call("git_diff", {})["files_changed"] == []

    tools.call("apply_patch", {"path": "calc.py", "patch": [{"old": "before", "new": "after"}]})
    tools.call("apply_patch", {"path": "new.py", "patch": [{"old": "", "new": "addition\n"}]})
    result = tools.call("git_diff", {})
    assert result["files_changed"] == ["calc.py", "new.py"]
    assert "-before\n+after\n" in result["patch"] and "+addition\n" in result["patch"]
