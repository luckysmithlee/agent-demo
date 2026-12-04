"""测试共用装配：把基线项目复制到临时工作区，并提供脚本模型和评测脚本的加载方式。"""

import json
from pathlib import Path

import pytest

from coding_agent.policy import Policy
from coding_agent.runtime import ModelTurn
from coding_agent.trace import Trace
from coding_agent.workspace import Workspace, copy_tree, snapshot

PROJECT = Path(__file__).resolve().parents[1] / "project"


def make_workspace(root: Path) -> tuple[Workspace, Policy, Trace]:
    """在 root 下复制基线项目，返回 (工作区, 由基线快照生成的策略, Trace)。"""
    workspace_dir = root / "workspace"
    copy_tree(PROJECT, workspace_dir)
    return Workspace(workspace_dir), Policy.for_workspace(workspace_dir, snapshot(PROJECT)), Trace(root / "trace.jsonl")


@pytest.fixture
def lab(tmp_path) -> tuple[Workspace, Policy, Trace]:
    """每个测试独享一份基线项目副本，互不影响。"""
    return make_workspace(tmp_path)


def decision(action: str, **args) -> str:
    """生成模型一轮决策的 JSON 文本。"""
    return json.dumps({"action": action, "args": args}, ensure_ascii=False)


class Scripted:
    """按顺序输出预设决策，记录每次收到的最后一条消息；用尽后再调用会抛出 StopIteration。"""

    def __init__(self, *contents: str, tokens: int | None = 10):
        self.contents = iter(contents)
        self.tokens = tokens
        self.received: list[str] = []

    def __call__(self, messages: list[dict[str, str]]) -> ModelTurn:
        self.received.append(messages[-1]["content"])
        return ModelTurn(next(self.contents), self.tokens)


def load_eval():
    """按路径加载 evals/run_eval.py；它不是包内模块，不能直接 import。"""
    import importlib.util

    path = Path(__file__).resolve().parents[1] / "evals" / "run_eval.py"
    spec = importlib.util.spec_from_file_location("coding_agent_eval", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
