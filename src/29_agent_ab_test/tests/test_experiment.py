"""实验调度与落盘测试：中断时取消排队任务，写盘中断不损坏已有结果。"""

import json
import time
from pathlib import Path

import pytest

from agent_ab_test.experiment import _write, run_experiment
from agent_ab_test.metrics import RunMetrics
from agent_ab_test.tasks import Fact, Task


def _tasks(count: int) -> list[Task]:
    """构造 count 个只含一条必答事实的任务；两个检索词用于满足脚本模式的 Planner。"""
    return [
        Task(
            id=f"t{index}",
            question="asyncio 如何取消任务？",
            official_domains=("docs.python.org",),
            queries=("asyncio cancel", "asyncio TaskGroup"),
            facts=(Fact(label="取消任务", answer_any=(("asyncio", "cancel"),), evidence_any=(("cancel",),)),),
        )
        for index in range(count)
    ]


def _corpus(tasks: list[Task]) -> dict[str, list[dict]]:
    """为每个任务准备同一份证据池，避免依赖 evals/corpus.json。"""
    docs = [{
        "title": "asyncio tasks",
        "url": "https://docs.python.org/3/library/asyncio-task.html",
        "excerpt": "Task.cancel() requests cancellation of the task.",
    }]
    return {task.id: docs for task in tasks}


def test_interrupt_cancels_queued_runs(monkeypatch, tmp_path) -> None:
    """主线程收到中断时取消尚未开始的任务，而不是把所有排队任务跑完再丢弃结果。"""
    tasks = _tasks(10)
    started: list[str] = []

    class QueuedModel:
        """第一个任务模拟 Ctrl-C，其余任务稍作停顿，模拟已排队、尚未结束的调用。"""

        def complete(self, messages: list[dict], *, role: str, tools: list[dict] | None = None) -> dict:
            # 停顿期间主线程有机会执行取消；若没有取消，这些任务会照常跑完。
            time.sleep(0.05)
            if len(started) == 1:
                raise KeyboardInterrupt
            raise RuntimeError("该任务本应被取消")

    def factory(task: Task, arm: str, metrics: RunMetrics) -> QueuedModel:
        started.append(task.id)
        return QueuedModel()

    monkeypatch.setattr("agent_ab_test.experiment._scripted_model", factory)
    out = tmp_path / "results.json"

    with pytest.raises(KeyboardInterrupt):
        run_experiment(tasks, mode="scripted", workers=1, corpus=_corpus(tasks), out=out)

    # 单并发下只启动第一个任务，最多再多一个恰好在取消前出队的任务；未修复时 20 行会全部跑完。
    assert len(started) <= 2


def test_interrupted_write_keeps_previous_results(monkeypatch, tmp_path) -> None:
    """写盘中断时已有结果保持完整可读，续跑不会丢掉此前的行。"""
    tasks = _tasks(2)
    out = tmp_path / "results.json"
    run_experiment(tasks, mode="scripted", workers=1, corpus=_corpus(tasks), out=out)
    rows = json.loads(out.read_text(encoding="utf-8"))["rows"]
    assert len(rows) == 4

    def interrupted_write_text(self: Path, data: str, *args: object, **kwargs: object) -> int:
        # 模拟写盘中断：目标文件先被截断，随后写入失败。
        with self.open("w", encoding="utf-8"):
            pass
        raise OSError("写盘中断")

    monkeypatch.setattr(Path, "write_text", interrupted_write_text)
    with pytest.raises(OSError):
        _write(out, tasks, rows, "scripted", ("single", "multi"))

    assert len(json.loads(out.read_text(encoding="utf-8"))["rows"]) == 4
