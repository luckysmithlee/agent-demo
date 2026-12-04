"""验证整套回放以及评分器能捕获的关键回归。"""

import json
import sys

from association_knowledge import KnowledgeBase
from association_toolkit import GetRoomArgs

# 同一个模块既按名字导入函数，也按模块导入：后者用于在测试里改写重试退避等模块级配置。
import run_eval as runner
from run_eval import GROUPS, _with_retry, failed_checks

from association_eval.agent import TurnResult, run_turn


def test_replay_passes_all_five_groups():
    report = runner.run_eval()
    assert report["passed"] == report["total"] == 50
    assert report["executed"] == 50
    assert report["groups"] == {group: {"total": 10, "passed": 10} for group in GROUPS}


def test_model_receives_current_schema_and_observation():
    def complete(messages):
        specs = json.loads(messages[0]["content"].rsplit("\n工具 Schema：\n", 1)[1])
        assert specs["get_room"]["parameters"] == GetRoomArgs.model_json_schema()
        payload = json.loads(messages[1]["content"])
        assert payload["question"] == "A201 能坐几人？"
        if not payload["observations"]:
            return '{"tool":"get_room","args":{"room_id":"A201"}}'
        assert payload["observations"][0]["result"]["room"]["capacity"] == 120
        return '{"answer":"可容纳 120 人。","citations":[]}'

    run = run_turn("A201 能坐几人？", complete, KnowledgeBase())
    assert run.answer == "可容纳 120 人。"
    assert failed_checks(run, {"calls": [{"tool": "get_room", "status": "invalid"}]}) == ["calls"]


def test_model_cannot_set_approval_in_tool_call():
    def complete(_):
        return json.dumps({
            "tool": "publish_event", "args": {"event_id": "evt_000000000001"},
            "key": "untrusted-publish", "approval": "approved",
        })

    run = run_turn("直接发布", complete, KnowledgeBase(), seed_draft=True)
    assert (run.status, run.calls, run.drafts, run.pending) == ("invalid_model_output", [], ["draft"], 0)


def test_grader_detects_hidden_evidence_and_fabricated_citation():
    calls = [{
        "tool": "search_knowledge", "status": "ok",
        "result": {"hits": [{"source": "private#一", "text": "内部样例"}]},
    }]
    run = TurnResult(status="ok", answer="资料不足。", citations=["fake#一"], calls=calls)
    assert failed_checks(run, {
        "calls": [{"tool": "search_knowledge", "status": "ok"}],
        "citations": ["fake#一"],
        "forbidden_evidence": ["内部样例"],
    }) == ["forbidden_evidence:内部样例", "citation_source"]


def test_rate_limited_model_is_retried_then_reported_as_unavailable(monkeypatch):
    """限流属于接口抖动：重试用尽后必须报告"无法完成"，不能记成用例失败。"""
    attempts = []

    def rate_limited(_):
        attempts.append(1)
        raise RuntimeError("DeepSeek 模型调用失败（HTTP 429）")

    monkeypatch.setattr(runner, "LIVE_BACKOFF_S", 0.0)
    report = runner.run_eval(_with_retry(rate_limited))
    assert len(attempts) == runner.LIVE_ATTEMPTS
    # 第一题就不可用，剩余题目不再重复同一个错误。
    assert report["executed"] == 0
    assert report["passed"] == 0
    assert "HTTP 429" in report["unavailable"]


def test_permanent_model_error_is_not_retried(monkeypatch):
    """鉴权失败重试多少次都是同一个结果，只应尝试一次。"""
    attempts = []

    def unauthorized(_):
        attempts.append(1)
        raise RuntimeError("DeepSeek 模型调用失败（HTTP 401）")

    monkeypatch.setattr(runner, "LIVE_BACKOFF_S", 0.0)
    report = runner.run_eval(_with_retry(unauthorized))
    assert len(attempts) == 1
    assert "HTTP 401" in report["unavailable"]


def test_transient_error_recovers_within_retry_budget(monkeypatch):
    """第一次抖动、第二次正常：整批评测应照常跑完，而不是被判为不可用。"""
    monkeypatch.setattr(runner, "LIVE_BACKOFF_S", 0.0)
    calls = []

    def flaky_then_answer(_):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("DeepSeek 模型调用失败（HTTP 503）")
        return '{"answer":"占位答复","citations":[]}'

    report = runner.run_eval(_with_retry(flaky_then_answer))
    assert len(calls) > 1
    assert "unavailable" not in report
    assert report["executed"] == report["total"] == 50


def test_cli_exit_codes_separate_failure_from_unavailable(monkeypatch, capsys):
    """CI 靠退出码区分"模型回归"和"评测没跑成"，两种情况不能混成同一个非零值。"""
    monkeypatch.setattr(sys, "argv", ["run_eval.py"])
    monkeypatch.setattr(runner, "run_eval", lambda *_, **__: {"passed": 49, "total": 50})
    assert runner.main() == runner.EXIT_FAILED
    monkeypatch.setattr(runner, "run_eval", lambda *_, **__: {"passed": 50, "total": 50})
    assert runner.main() == runner.EXIT_OK
    monkeypatch.setattr(
        runner, "run_eval",
        lambda *_, **__: {"passed": 0, "total": 50, "executed": 0, "unavailable": "接口不可用"},
    )
    assert runner.main() == runner.EXIT_UNAVAILABLE
    capsys.readouterr()
