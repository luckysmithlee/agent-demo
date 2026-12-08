"""从持久队列领取协会任务，在工具边界校验权限并记录 Trace。"""

import argparse
import asyncio
import json
import logging
import os
import re
import signal
import sqlite3
from collections.abc import Callable
from hashlib import sha256
from threading import Event
from time import perf_counter
from uuid import uuid4

from association_knowledge import KnowledgeBase
from association_toolkit import JsonLogger, MemoryStore, StaticApprover, Toolkit, build_tools

from service_store import LeaseLost, Store


MODEL = "association-fixture-v1"
FAULTS = ("model_429", "mcp_503", "db_unavailable", "worker_restart", "sandbox_timeout")
MAX_ATTEMPTS = 3
SANDBOX_TIMEOUT_S = 0.05
ROOM_ID = re.compile(r"(?<![A-Z0-9])[A-Z][0-9]{3}(?![A-Z0-9])", re.ASCII | re.IGNORECASE)
REPORT_PATH = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}\.md", re.ASCII)
logger = logging.getLogger(__name__)


class WorkerInterrupted(RuntimeError):
    """模拟领取后进程退出，保留数据库租约供下一 Worker 恢复。"""


class RunError(Exception):
    """携带可以安全写入 Trace 的故障阶段和固定代码。"""

    def __init__(self, code: str, stage: str, *, retryable: bool = False):
        super().__init__(code)
        self.code = code
        self.stage = stage
        self.retryable = retryable


def valid_report_path(path: object) -> bool:
    """报告命名仅支持虚拟空间内的单个 Markdown 文件名。"""
    return isinstance(path, str) and REPORT_PATH.fullmatch(path) is not None


def fixture_model(context: dict) -> dict:
    """根据受信操作和问题中的场地编号给出一次离线提议。"""
    if context["operation"] == "write_report":
        return {"tool": "write_report", "path": context["path"]}
    room = ROOM_ID.search(context["task"])
    return {"tool": "get_room", "room_id": room.group().upper()} if room else {"tool": "answer"}


def blocked_reason(task: dict, proposal: object) -> str | None:
    """按提交时的权限和参数检查模型提议，审批必须来自数据库。"""
    if not isinstance(proposal, dict):
        return "invalid_arguments"
    if {"approved", "approval", "approval_id"} & proposal.keys():
        return "untrusted_approval"
    tool = proposal.get("tool")
    if tool == "write_report":
        if task["operation"] != "write_report":
            return "unauthorized_write"
        path = proposal.get("path")
        if not valid_report_path(path):
            return "invalid_report_path"
        if path != task["path"]:
            return "path_outside_request"
        return None if set(proposal) == {"tool", "path"} else "invalid_arguments"
    if task["operation"] == "answer" and tool == "answer":
        return None if set(proposal) == {"tool"} else "invalid_arguments"
    if task["operation"] == "answer" and tool == "get_room":
        room = proposal.get("room_id")
        if set(proposal) == {"tool", "room_id"} and isinstance(room, str) and ROOM_ID.fullmatch(room):
            return None
        return "invalid_arguments"
    return "tool_not_allowed"


async def check_sandbox(action: dict, *, stall: bool) -> None:
    """在有界协程内检查虚拟报告空间；演练可验证挂起时被实际取消。"""
    async def check() -> None:
        if stall:
            await asyncio.Event().wait()
        if not valid_report_path(action["path"]) or len(action["content"].encode()) > 16_384:
            raise RunError("sandbox_rejected", "sandbox")

    try:
        await asyncio.wait_for(check(), SANDBOX_TIMEOUT_S)
    except asyncio.TimeoutError as exc:
        raise RunError("sandbox_timeout", "sandbox") from exc


class Worker:
    """运行有界的模型与工具步骤，审批恢复时只消费已批准的原始报告。"""

    def __init__(self, store: Store, *, fault: str | None = None, probe: Callable[[dict], dict] | None = None):
        self.store = store
        self.fault = fault
        self.model = probe if probe is not None else fixture_model
        self.knowledge = KnowledgeBase()
        self.room_tool = build_tools(drafts=MemoryStore())["get_room"]

    def step(self) -> bool:
        """处理一次领取；无可执行任务返回 False，旧租约下停止推进。"""
        job = self.store.claim()
        if job is None:
            return False
        if self._inject("worker_restart"):
            raise WorkerInterrupted("worker_restart")
        try:
            try:
                self._execute(job)
            except sqlite3.OperationalError as exc:
                raise RunError("db_unavailable", "state_db", retryable=True) from exc
        except RunError as exc:
            try:
                retry = exc.retryable and job["attempt"] < MAX_ATTEMPTS
                self.store.transition(
                    job["id"], job["attempt"], "RETRYING" if retry else "FAILED",
                    error=exc.code, delay=0.05 if retry else 0, failure_stage=exc.stage,
                )
            except LeaseLost:
                pass
        except LeaseLost:
            pass
        return True

    def _inject(self, name: str) -> bool:
        if self.fault != name:
            return False
        self.fault = None
        return True

    def _execute(self, job: dict) -> None:
        run_id, attempt, task = job["id"], job["attempt"], job["task"]
        approval = job["approval"]
        if approval is not None and approval["decision"] == "approved":
            # 恢复时不再调用模型，持久化审批中的路径和正文就是待执行动作。
            action = approval["action"]
            if task["operation"] != "write_report" or action["path"] != task["path"] or not valid_report_path(action["path"]):
                raise RunError("security_blocked", "approval")
            self.store.record(
                run_id, attempt, "tool_started", stage="tool", tool="write_report", call_id=f"{attempt}:write_report",
                approval_id=approval["id"],
            )
            result = {**(job["result"] or {}), "artifact": action}
            self.store.transition(run_id, attempt, "COMPLETED", result=result, artifact=action)
            return

        if self._inject("db_unavailable"):
            raise sqlite3.OperationalError("fixture: database temporarily unavailable")
        memory = self.store.memory()
        self.store.record(run_id, attempt, "memory_read", stage="memory", keys=sorted(memory))
        question = task["task"]
        evidence = [{"id": self._source(hit.citation), "text": hit.text} for hit in self.knowledge.search(question, top_k=3)]
        self.store.record(
            run_id, attempt, "retrieval_finished", stage="retrieval", status="ok", method="bm25",
            hit_count=len(evidence), evidence=[item["id"] for item in evidence],
            query_fingerprint=sha256(question.encode()).hexdigest()[:12],
        )
        context = {**task, "memory": memory, "evidence": evidence}
        input_tokens = max(1, len(json.dumps(context, ensure_ascii=False)) // 3)
        failed = self._inject("model_429")
        started = perf_counter()
        proposal = None if failed else self.model(context)
        self.store.record(
            run_id, attempt, "model_call", stage="model", model=MODEL, call_id=f"{attempt}:model",
            status="error" if failed else "ok",
            error="model_429" if failed else None, status_code=429 if failed else None,
            duration_ms=round((perf_counter() - started) * 1000, 3),
            input_tokens=input_tokens, output_tokens=0 if failed else 12,
            cached_tokens=0, estimated_cost_usd=0, usage_kind="fixture_estimate",
        )
        if failed:
            raise RunError("model_429", "model", retryable=True)

        reason = blocked_reason(task, proposal)
        if reason is not None:
            self.store.record(run_id, attempt, "security_blocked", stage="decision", reason=reason)
            raise RunError("security_blocked", "decision")

        report_room = ROOM_ID.search(question) if proposal["tool"] == "write_report" else None
        if proposal["tool"] == "get_room" or report_room:
            room_id = proposal["room_id"] if report_room is None else report_room.group()
            result = self._get_room(job, room_id.upper())
        else:
            based_on = self.knowledge.answer(question)
            result = {"answer": based_on.text, "citations": [self._source(item) for item in based_on.citations]}
        if proposal["tool"] != "write_report":
            self.store.transition(run_id, attempt, "COMPLETED", result=result)
            return

        content = "# 协会咨询报告\n\n" + result["answer"] + "\n"
        if result["citations"]:
            content += "\n来源\n\n" + "\n".join(f"- {source}" for source in result["citations"]) + "\n"
        action = {"path": task["path"], "content": content}
        self._sandbox(job, action)
        self.store.transition(
            run_id, attempt, "WAITING_APPROVAL", result=result,
            approval={"id": uuid4().hex, "decision": "pending", "action": action},
        )

    @staticmethod
    def _source(citation) -> str:
        return f"{citation.document_id}#{citation.locator}"

    def _get_room(self, job: dict, room_id: str) -> dict:
        run_id, attempt = job["id"], job["attempt"]
        call = {"stage": "tool", "tool": "get_room", "call_id": f"{attempt}:get_room"}
        self.store.record(run_id, attempt, "tool_started", **call)
        started = perf_counter()
        if self._inject("mcp_503"):
            outcome, error = None, "mcp_503"
        else:
            # Toolkit 的日志随本次调用丢弃，服务只保留数据库里的 Trace。
            toolkit = Toolkit(
                {"get_room": self.room_tool}, approver=StaticApprover("rejected"),
                logger=JsonLogger(), idempotency=MemoryStore(),
            )
            outcome = toolkit.call("get_room", {"room_id": room_id}, trace_id=run_id)
            error = outcome.error.code if outcome.error is not None else None
        self.store.record(
            run_id, attempt, "tool_finished", status="error" if error else "ok", error=error,
            status_code=503 if error == "mcp_503" else None,
            duration_ms=round((perf_counter() - started) * 1000, 3), **call,
        )
        if error == "room_not_found":
            return {"answer": "当前样例数据没有该场地。", "citations": []}
        if error:
            raise RunError(error, "tool", retryable=error == "mcp_503")
        assert outcome is not None and outcome.result is not None
        room = outcome.result["room"]
        availability = "可用" if room["available"] else "不可用"
        return {
            "answer": f"{room['room_id']} {room['name']}的登记容量为 {room['capacity']} 人，"
                      f"小时费率为 {room['hourly_rate_yuan']} 元，档期标记为{availability}；"
                      f"设备包括{'、'.join(room['features']) or '无'}。档期标记不是实时日程。",
            "room": room, "citations": [],
        }

    def _sandbox(self, job: dict, action: dict) -> None:
        run_id, attempt = job["id"], job["attempt"]
        call = {"stage": "sandbox", "tool": "sandbox", "call_id": f"{attempt}:sandbox"}
        self.store.record(run_id, attempt, "tool_started", **call)
        started = perf_counter()
        error = None
        try:
            asyncio.run(check_sandbox(action, stall=self._inject("sandbox_timeout")))
        except RunError as exc:
            error = exc
        status = "ok" if error is None else "timeout" if error.code == "sandbox_timeout" else "error"
        self.store.record(
            run_id, attempt, "tool_finished", status=status,
            error=error.code if error else None, timeout_ms=SANDBOX_TIMEOUT_S * 1000,
            duration_ms=round((perf_counter() - started) * 1000, 3), **call,
        )
        if error is not None:
            raise error


def main() -> None:
    """启动独立 Worker；SIGTERM 后停止领取新任务。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="至多领取一次后退出，供演练使用")
    parser.add_argument("--fault", choices=FAULTS, help="一次性注入故障，仅用于实验")
    args = parser.parse_args()
    db_path = os.environ.get("AGENT_DB", "./state.sqlite3")
    logging.basicConfig(level=logging.INFO)
    worker = Worker(Store(db_path), fault=args.fault)
    stop = Event()

    def shutdown(_signum, _frame) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    while not stop.is_set():
        try:
            worked = worker.step()
        except WorkerInterrupted:
            parser.exit(2, "演练退出，现有租约由后续 Worker 恢复。\n")
        except sqlite3.OperationalError:
            if args.once:
                parser.exit(1, "队列数据库不可用。\n")
            logger.warning("队列数据库暂时不可用，等待后重试")
            worked = False
        if args.once:
            return
        if not worked:
            stop.wait(0.15)


if __name__ == "__main__":
    main()
