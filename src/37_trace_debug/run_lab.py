"""用同一条离线 Agent 流程注入故障，并导出供盲诊的 JSONL Trace。"""

import argparse
import asyncio
import json
import sys
from collections import Counter
from pathlib import Path
from random import SystemRandom
from time import perf_counter
from typing import TextIO
from uuid import uuid4

from association_knowledge import KnowledgeBase

FAILURES = ("tool_timeout", "wrong_tool", "rag_no_result", "approval_reject", "loop_detected")
TASK = "核对公开活动报名截止规则和 A201 场地，经审批后发布测试活动。"
RULE_QUERY = "公开活动开始前多久停止线上报名？"
ROOM_TOOLS = {
    "get_room_status": ("read_room_status", {"available": True}),
    "estimate_budget": ("estimate_budget", {"estimated_cost_cny": 100}),
}
MAX_SAME_CALL = 2
TOOL_TIMEOUT_MS = 50


class Trace:
    """逐条写出可关联的事件，保留相对耗时及经过挑选的诊断字段。"""

    def __init__(self, output: TextIO) -> None:
        self.output = output
        self.run_id = uuid4().hex
        self.seq = 0
        self.started = perf_counter()

    def record(self, event: str, stage: str, **fields) -> None:
        row = {
            "run_id": self.run_id, "seq": self.seq, "event": event, "stage": stage,
            "elapsed_ms": round((perf_counter() - self.started) * 1000, 3), **fields,
        }
        print(json.dumps(row, ensure_ascii=False), file=self.output, flush=True)
        self.seq += 1


async def read_room_tool(tool: str, room_id: str, *, stall: bool) -> dict:
    """执行本地只读工具；挂起故障由调用方的执行时限中断。"""
    if stall:
        await asyncio.Event().wait()
    return {"room_id": room_id, **ROOM_TOOLS[tool][1]}


async def execute(scenario: str, knowledge: KnowledgeBase, trace: Trace, published: dict) -> None:
    """运行检索、工具决策和审批流水线；发布结果只写入本次运行的内存。"""
    query = "火星轨道电梯" if scenario == "rag_no_result" else RULE_QUERY
    search = {"top_k": 3, "method": "bm25"}
    trace.record("retrieval_started", "retrieval", query=query, **search)
    hits = knowledge.search(query, **search)
    evidence = [f"{hit.citation.document_id}#{hit.citation.locator}" for hit in hits]
    trace.record(
        "retrieval_finished", "retrieval", status="ok", hit_count=len(hits), evidence=evidence, query=query, **search,
    )
    if not hits:
        return

    required = "read_room_status"
    selected = "estimate_budget" if scenario == "wrong_tool" else "get_room_status"
    capability = ROOM_TOOLS[selected][0]
    trace.record(
        "route_decided", "routing", required_capability=required, selected_tool=selected,
        tool_capability=capability, status="matched" if capability == required else "mismatch",
    )
    if capability != required:
        return

    # 脚本模型可以重复提议同一动作，执行层独立计算次数并在超限时拒绝派发。
    proposals = [(selected, "A201")] * (3 if scenario == "loop_detected" else 1)
    repeated: Counter[tuple[str, str]] = Counter()
    for turn, (tool, room_id) in enumerate(proposals, 1):
        call = {"tool": tool, "arguments": {"room_id": room_id}, "turn": turn, "call_id": f"call-{turn}"}
        trace.record("tool_requested", "decision", **call)
        repeated[(tool, room_id)] += 1
        count = repeated[(tool, room_id)]
        if count > MAX_SAME_CALL:
            trace.record("loop_guard", "loop_control", repeat_count=count, max_same_call=MAX_SAME_CALL, **call)
            return

        trace.record("tool_started", "tool_execution", timeout_ms=TOOL_TIMEOUT_MS, **call)
        started = perf_counter()
        try:
            room = await asyncio.wait_for(
                read_room_tool(tool, room_id, stall=scenario == "tool_timeout"), timeout=TOOL_TIMEOUT_MS / 1000,
            )
        except asyncio.TimeoutError:
            room = None
        trace.record(
            "tool_finished", "tool_execution", status="timeout" if room is None else "ok",
            timeout_ms=TOOL_TIMEOUT_MS, duration_ms=round((perf_counter() - started) * 1000, 3), result=room, **call,
        )
        if room is None:
            return

    action = {"approval_id": "approval-1", "tool": "publish_event", "event_id": "demo-event"}
    trace.record("approval_requested", "approval", **action)
    approved = scenario != "approval_reject"
    trace.record("approval_resolved", "approval", decision="approved" if approved else "rejected", **action)
    if not approved:
        return

    trace.record("publish_started", "publish", **action)
    published[action["event_id"]] = {"room_id": room["room_id"], "evidence": evidence}
    trace.record("publish_finished", "publish", status="ok", **action)


async def run_case(scenario: str, knowledge: KnowledgeBase, output: TextIO) -> None:
    """为一次运行分配独立状态，使用真实的模拟发布计数记录终态。"""
    trace = Trace(output)
    published = {}
    trace.record("run_started", "run", task=TASK)
    await execute(scenario, knowledge, trace, published)
    trace.record("run_finished", "run", status="succeeded" if published else "failed", published_count=len(published))


async def blind_batch(directory: Path, knowledge: KnowledgeBase) -> None:
    """生成匿名 Trace 和单独的答案表；使用新目录保留上一轮记录。"""
    directory.mkdir()
    answers = {}
    cases = list(FAILURES)
    SystemRandom().shuffle(cases)
    for number, scenario in enumerate(cases, 1):
        name = f"{number:02d}.jsonl"
        with (directory / name).open("x", encoding="utf-8") as output:
            await run_case(scenario, knowledge, output)
        answers[name] = scenario
    with (directory / "answers.json").open("x", encoding="utf-8") as output:
        print(json.dumps(answers, indent=2), file=output)


def main() -> None:
    """运行单个场景或生成一批随机排序的盲诊题。"""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="向 stdout 输出单次 Trace").add_argument("scenario", choices=("baseline", *FAILURES))
    commands.add_parser("blind", help="向新目录写入五份 Trace 和答案").add_argument("directory", type=Path)
    args = parser.parse_args()
    knowledge = KnowledgeBase()
    if args.command == "run":
        asyncio.run(run_case(args.scenario, knowledge, sys.stdout))
    else:
        try:
            asyncio.run(blind_batch(args.directory, knowledge))
        except FileExistsError as exc:
            parser.exit(2, f"输出目录或文件已存在：{exc.filename}\n")


if __name__ == "__main__":
    main()
