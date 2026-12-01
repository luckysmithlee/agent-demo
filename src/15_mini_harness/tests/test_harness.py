"""通过脚本模型验证运行循环和工作区边界。"""

import asyncio
import json

import pytest

from mini_harness.runtime import FinalAnswer, Limits, MiniHarness
from mini_harness.state import MemoryStateStore
from mini_harness.tools import ToolCall, Tools
from mini_harness.workspace import Workspace


class ScriptedModel:
    """按顺序输出预设决策，记录每轮收到的上下文和工具描述。"""

    def __init__(self, *decisions):
        self.decisions = iter(decisions)
        self.contexts = []
        self.schemas = []

    async def decide(self, *, context, tools):
        self.contexts.append(json.loads(context))
        self.schemas.append(tools)
        return next(self.decisions)


def test_read_then_write_after_approval(tmp_path):
    (tmp_path / "source.md").write_text("测试证据", encoding="utf-8")
    (tmp_path / "alias.md").symlink_to("source.md")
    (tmp_path / "reports").mkdir()
    output = tmp_path / "reports" / "report.md"
    model = ScriptedModel(
        ToolCall("read_file", {"path": "alias.md"}),
        ToolCall("write_file", {"path": "reports/report.md", "content": "测试报告"}),
        FinalAnswer("报告已保存。"),
    )
    approvals = []

    async def approve(call):
        assert not output.exists()
        approvals.append((call.name, call.arguments.copy()))
        # 审批回调持有的参数副本不能改变即将执行的写入。
        call.arguments["path"] = "unapproved.md"
        return True

    store = MemoryStateStore()
    tools = Tools()
    harness = MiniHarness(model, tools, Workspace(tmp_path), store, Limits(), approve=approve)

    async def run_and_load():
        result = await harness.run("阅读证据并保存报告")
        return result, await store.load(result.run_id)

    result, state = asyncio.run(run_and_load())

    assert (result.status, result.answer) == ("completed", "报告已保存。")
    assert approvals == [("write_file", {"path": "reports/report.md", "content": "测试报告"})]
    assert output.read_text(encoding="utf-8") == "测试报告"
    assert not (tmp_path / "unapproved.md").exists()
    assert model.contexts[0]["task"] == "阅读证据并保存报告"
    assert model.contexts[1]["observations"][-1]["text"] == "测试证据"
    assert model.contexts[2]["observations"][-1]["status"] == "ok"
    assert model.schemas == [tools.schemas()] * 3
    assert state.done and state.turns == 3 and state.result == result
    assert harness.trace.events
    assert all(event["run_id"] == result.run_id for event in harness.trace.events)


async def approval_unavailable(_call):
    raise RuntimeError("审批服务不可用")


@pytest.mark.parametrize(
    ("options", "status"), [({}, "denied"), ({"approve": approval_unavailable}, "error")]
)
def test_write_requires_approval(tmp_path, options, status):
    model = ScriptedModel(
        ToolCall("write_file", {"path": "report.md", "content": "测试报告"}),
        FinalAnswer("写入需要审批。"),
    )
    harness = MiniHarness(model, Tools(), Workspace(tmp_path), MemoryStateStore(), Limits(), **options)

    result = asyncio.run(harness.run("保存报告"))

    assert result.status == "completed"
    assert model.contexts[1]["observations"][-1]["status"] == status
    assert not (tmp_path / "report.md").exists()


def test_turn_limit_stops_before_next_model_call(tmp_path):
    (tmp_path / "source.md").write_text("测试证据", encoding="utf-8")
    model = ScriptedModel(ToolCall("read_file", {"path": "source.md"}))
    harness = MiniHarness(
        model, Tools(), Workspace(tmp_path), MemoryStateStore(), Limits(max_turns=1)
    )

    assert asyncio.run(harness.run("阅读证据")).status == "turn_limit"
    assert len(model.contexts) == 1


def test_context_limit_stops_before_first_model_call(tmp_path):
    model = ScriptedModel()
    harness = MiniHarness(
        model, Tools(), Workspace(tmp_path), MemoryStateStore(), Limits(max_context_chars=32)
    )

    assert asyncio.run(harness.run("上下文超限" * 20)).status == "context_limit"
    assert not model.contexts


def test_large_observation_keeps_latest_status(tmp_path):
    (tmp_path / "source.md").write_text("一行证据\n" * 300, encoding="utf-8")
    model = ScriptedModel(
        ToolCall("read_file", {"path": "source.md"}),
        FinalAnswer("上下文只容纳工具状态。"),
    )
    harness = MiniHarness(model, Tools(), Workspace(tmp_path), MemoryStateStore(), Limits(max_context_chars=250))

    assert asyncio.run(harness.run("阅读证据")).status == "completed"
    assert model.contexts[1]["observations"] == [
        {"tool": "read_file", "status": "ok", "text": "", "omitted": True}
    ]


def test_workspace_rejects_escape_through_parent_or_symlink(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    sibling = tmp_path / "workspace-backup"
    sibling.mkdir()
    private_file = sibling / "private.md"
    private_file.write_text("工作区外的内容", encoding="utf-8")
    (root / "outside.md").symlink_to(private_file)
    workspace = Workspace(root)

    for path in ("../workspace-backup/private.md", "outside.md", str(private_file)):
        with pytest.raises(PermissionError):
            workspace.safe_path(path)
        with pytest.raises(PermissionError):
            workspace.read_file(path)
        with pytest.raises(PermissionError):
            workspace.write_file(path, "尝试修改")

    assert private_file.read_text(encoding="utf-8") == "工作区外的内容"
