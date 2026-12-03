"""盲票测试：左右洗牌后仍能还原为 single/multi 并正确计票。"""

import csv
import json

from agent_ab_test.ballot import BALLOT_KEY, generate, tally


def _row(task_id: str, arm: str, answer: str) -> dict:
    return {
        "task_id": task_id,
        "arm": arm,
        "question": "asyncio 如何取消任务？",
        "result": {
            "answer": answer,
            "claims": [{"text": "asyncio Task.cancel cancels a task", "source_ids": ["S1"]}],
            "error": None,
        },
        "evaluation": {
            "claim_support": [{"text": "asyncio Task.cancel cancels a task", "supported": True, "source_ids": ["S1"]}],
            "cited_urls": ["https://docs.python.org/3/library/asyncio-task.html"],
        },
    }


def test_generate_and_tally(tmp_path) -> None:
    report = {"per_task": [
        _row("t1", "single", "单 Agent 答案"),
        _row("t1", "multi", "多 Agent 答案"),
    ]}
    info = generate(report, tmp_path)
    assert info["pairs"] == 1
    assert (tmp_path / "ballot.html").exists()
    assert (tmp_path / "ballot.csv").exists()
    html = (tmp_path / "ballot.html").read_text(encoding="utf-8")
    assert '"single"' not in html and '"multi"' not in html

    key = json.loads((tmp_path / BALLOT_KEY).read_text(encoding="utf-8"))
    votes = tmp_path / "votes.csv"
    with votes.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["task_id", "winner", "note"])
        writer.writerow(["t1", "left", "左侧更完整"])

    result = tally(votes, tmp_path / BALLOT_KEY)
    assert result["decisive_votes"] == 1
    assert result["multi_wins"] + result["single_wins"] == 1
    expected = "multi" if key["t1"]["left"] == "multi" else "single"
    assert result[f"{expected}_wins"] == 1
