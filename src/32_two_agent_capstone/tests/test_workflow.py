"""检查黑盒换接、控制权交接和审批写入边界。"""

import json
from pathlib import Path

import pytest

from two_agent_capstone.research import CAPABILITY
from two_agent_capstone.workflow import COORDINATOR, RESEARCH, Capstone, WorkflowError


class BlackBoxResearch:
    """仅实现 JSON 接口，Coordinator 可换接这个独立实现。"""

    def __init__(self, response_task=None):
        self.tasks = []
        self.response_task = response_task

    def request(self, task_json):
        task = json.loads(task_json)
        assert task.keys() == {"capability", "task_id", "case_id", "goal", "question"}
        assert task["capability"] == CAPABILITY
        self.tasks.append(task)
        return json.dumps({
            "task_id": self.response_task or task["task_id"],
            "artifact": {
                "status": "success",
                "facts": [{"claim": "外部已核实的事实", "source_ids": ["S1"]}],
                "sources": [{"id": "S1", "title": "外部来源", "url": "https://example.org/source"}],
                "uncertainties": [],
            },
        })


def test_tool_keeps_control_and_rejects_mismatched_research(tmp_path):
    service = BlackBoxResearch(response_task="python-repro")
    app = Capstone(tmp_path, research=service)
    with pytest.raises(WorkflowError, match="任务不匹配"):
        app.start("git-workshop")
    assert app.session is None
    assert not list(tmp_path.iterdir())

    service.response_task = None
    app.start("git-workshop")
    assert app.session.owner == COORDINATOR
    assert app.session.status == "pending_approval"
    assert "外部已核实的事实" in app.session.plan
    assert not list(tmp_path.iterdir())


def test_handoff_routes_follow_up_and_cannot_approve_until_return(tmp_path):
    service = BlackBoxResearch()
    app = Capstone(tmp_path, research=service)
    app.start("python-repro")
    assert app.session.owner == RESEARCH
    assert app.session.approval is None
    with pytest.raises(WorkflowError):
        app.decide("unknown", "approve")
    app.follow_up("CI 应如何检查锁文件？")
    assert [task["question"] for task in service.tasks] == [None, "CI 应如何检查锁文件？"]
    assert service.tasks[0]["task_id"] != service.tasks[1]["task_id"]
    assert app.session.events[-1]["actor"] == RESEARCH
    app.return_to_coordinator()
    assert app.session.owner == COORDINATOR
    assert app.session.status == "pending_approval"
    assert not list(tmp_path.iterdir())


def test_approval_does_not_overwrite_and_cannot_be_replayed(tmp_path):
    app = Capstone(tmp_path)
    app.start("git-workshop")
    approval = app.session.approval
    target = Path(approval.target)
    target.write_text("已有文件", encoding="utf-8")
    with pytest.raises(WorkflowError, match="仍待处理"):
        app.decide(approval.id, "approve")
    assert target.read_text(encoding="utf-8") == "已有文件"
    assert list(tmp_path.iterdir()) == [target]
    assert app.session.status == "pending_approval"
    target.unlink()
    app.decide(approval.id, "approve")
    with pytest.raises(WorkflowError):
        app.decide(approval.id, "approve")
    assert target.read_text(encoding="utf-8") == approval.parameters["content"]
