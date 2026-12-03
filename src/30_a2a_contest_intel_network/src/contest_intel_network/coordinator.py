"""Agent A：Coordinator。

只持有 B、C 的地址与凭据，通过 A2A 客户端完成「发现能力 → 提交任务 → 接收状态 → 接收产物」。
本模块不导入任何服务实现：B、C 的内部代码可以换成任何框架，Coordinator 无需修改。
这一约束由 tests/test_protocol.py 静态检查。
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from typing import Any, Mapping

from .client import A2AClient, A2AError, RetryPolicy, TaskDeadlineExceeded, VersionMismatchError
from .protocol import (
    DISCOVERY_AUDIENCE,
    DISCOVERY_URL,
    PREP_AUDIENCE,
    PREP_URL,
    TASK_NOT_CANCELABLE,
    new_id,
    new_trace_id,
)
from .transport import Transport, TransportError

DISCOVERY_SKILL_ID = "discover_contests"
PREP_SKILL_ID = "build_prep_plan"
SCHEMA_VERSION = "1"


@dataclass
class Step:
    """对一次技能调用的记录，用于核对协议行为：重试了几次、轮询了几次、最终状态是什么。"""

    service: str
    skill_id: str
    card_version: str | None = None
    task_id: str | None = None
    state: str | None = None
    attempts: int = 0  # 提交任务时实际发出的请求数（含重试）
    polls: int = 0  # 等待终态时查询状态的次数
    elapsed_ms: int = 0
    error: str | None = None


@dataclass
class CoordinatorReport:
    """一次协调的结果。status 为 ok（两步都成功）、partial（比赛已找到但备赛计划失败）或 failed。"""

    trace_id: str
    context_id: str
    steps: list[Step] = field(default_factory=list)
    status: str = "ok"
    contests: list[dict[str, Any]] | None = None
    prep_plan: dict[str, Any] | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "context_id": self.context_id,
            "status": self.status,
            "contests": self.contests,
            "prep_plan": self.prep_plan,
            "error": self.error,
            "steps": [step.__dict__ for step in self.steps],
        }


class StepError(Exception):
    """某个技能调用没有产出可用产物。`reason` 是机器可读的原因，`detail` 是补充说明。"""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


class Coordinator:
    """协调比赛发现与技术准备两个服务。`budget` 是整次协调的总时间预算，按阶段分配给各次等待。"""

    def __init__(
        self,
        transport: Transport,
        *,
        tokens: Mapping[str, str] | None = None,
        budget: float = 20.0,
        request_timeout: float = 5.0,
        poll_interval: float = 0.05,
        retry: RetryPolicy | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self.budget = budget
        self.poll_interval = poll_interval
        self._transport = transport
        self._tokens = dict(tokens or {})
        self._retry = retry
        self._request_timeout = request_timeout
        self._rng = rng or random.Random(0)  # 固定种子只用于退避抖动，保证示例输出可复现
        self._trace_id = ""
        self._clients: dict[str, A2AClient] = {}
        self._active: list[tuple[A2AClient, str]] = []  # 仍在远端运行的任务，异常退出时统一取消

    async def run(self, request: dict[str, Any]) -> CoordinatorReport:
        """执行一次协调。`request` 支持 topic、within_days、weeks 和可选的 contest_id。"""
        started = time.monotonic()
        self._trace_id = new_trace_id()
        self._clients.clear()
        self._active.clear()
        report = CoordinatorReport(trace_id=self._trace_id, context_id=new_id())
        discovery = self._client(DISCOVERY_URL, DISCOVERY_AUDIENCE)
        prep = self._client(PREP_URL, PREP_AUDIENCE)
        try:
            # 第一步：发现能力。读取 Agent Card，确认对方提供所需技能及其契约版本。
            await discovery.discover()
            await prep.discover()
            self._require_skill(discovery.card, DISCOVERY_SKILL_ID)
            self._require_skill(prep.card, PREP_SKILL_ID)

            # 第二步：请 B 查找比赛。等待预算取总预算的一半，给后续步骤留出时间。
            contest_task = await self._invoke(
                report,
                discovery,
                "contest-discovery",
                DISCOVERY_SKILL_ID,
                {"topic": request.get("topic"), "within_days": request.get("within_days", 90)},
                report.context_id,
                deadline=started + self.budget / 2,
            )
            contests = (await self._artifact_data(report, discovery, contest_task))[0]["contests"]
            report.contests = contests
            chosen = self._choose_contest(contests, request.get("contest_id"))

            # 第三步：把选中的比赛交给 C 生成备赛计划。
            prep_task = await self._invoke(
                report,
                prep,
                "technical-prep",
                PREP_SKILL_ID,
                {"contest": chosen, "weeks": request.get("weeks", 4)},
                report.context_id,
                deadline=started + self.budget,
            )
            report.prep_plan = (await self._artifact_data(report, prep, prep_task))[0]
        except StepError as exc:
            self._apply_failure(report, exc)
        except (A2AError, VersionMismatchError, TransportError) as exc:
            # 发现阶段的协议层错误（认证失败、版本不符、连接失败等）：重试没有意义，需要修正配置。
            step = Step(service="agent-card", skill_id="discover")
            report.steps.append(step)
            self._apply_failure(report, StepError(type(exc).__name__, str(exc)))
        finally:
            # 不论正常结束、业务失败还是调用方取消，都清理仍在远端运行的任务。
            # `_invoke` 只在任务进入终态或明确取消后才移除活动记录，所以这里仍能找到它们。
            await self._cancel_active()
        return report

    # ------------------------------------------------------------------ 内部实现
    def _client(self, base_url: str, audience: str) -> A2AClient:
        if base_url not in self._clients:
            self._clients[base_url] = A2AClient(
                self._transport,
                base_url,
                token=self._tokens.get(audience),
                retry=self._retry,
                request_timeout=self._request_timeout,
                trace_id=self._trace_id,
                rng=self._rng,
            )
        return self._clients[base_url]

    @staticmethod
    def _require_skill(card: dict[str, Any] | None, skill_id: str) -> None:
        """确认卡片中有所需技能，且它支持 Coordinator 使用的契约版本。"""
        skill = next((item for item in (card or {}).get("skills", []) if item.get("id") == skill_id), None)
        if skill is None:
            raise StepError("capability_missing", f"卡片中没有技能 {skill_id}")
        if SCHEMA_VERSION not in skill.get("schemaVersions", []):
            raise StepError("schema_version_mismatch", f"技能 {skill_id} 不支持契约版本 {SCHEMA_VERSION}")

    @staticmethod
    def _choose_contest(contests: list[dict[str, Any]], contest_id: str | None) -> dict[str, Any]:
        """按调用方指定的编号选择比赛；未指定时取报名截止最早的一场。"""
        if not contests:
            raise StepError("no_contests", "时间窗口内没有可报名的比赛")
        if contest_id is None:
            return contests[0]
        for contest in contests:
            if contest.get("contest_id") == contest_id:
                return contest
        raise StepError("contest_not_found", f"比赛 {contest_id} 不在发现结果中")

    async def _invoke(
        self,
        report: CoordinatorReport,
        client: A2AClient,
        service: str,
        skill_id: str,
        data: dict[str, Any],
        context_id: str,
        *,
        deadline: float,
    ) -> dict[str, Any]:
        """对一个服务执行「提交 → 等待终态」并记录 Step。非 completed 的终态和等待超时都转为 StepError。"""
        step = Step(service=service, skill_id=skill_id, card_version=(client.card or {}).get("version"))
        report.steps.append(step)
        started = time.monotonic()
        task_id: str | None = None
        settled = False
        try:
            # 每次业务调用生成一个幂等键：提交阶段的自动重试沿用同一个键，不会创建重复任务。
            task = await client.send_task(skill_id, data, context_id=context_id, idempotency_key=new_id(), schema_version=SCHEMA_VERSION)
            task_id = task["id"]
            step.task_id = task_id
            step.attempts = client.last_attempts
            step.state = task["status"]["state"]
            self._active.append((client, task_id))
            task = await client.wait_until_terminal(task_id, deadline=deadline, poll_interval=self.poll_interval)
            step.polls = client.last_polls
            step.state = task["status"]["state"]
            if step.state != "completed":
                error = task["status"].get("error") or {}
                # 任务已经进入 failed/rejected 终态，无需再取消，活动记录可以安全移除。
                settled = True
                raise StepError(str(error.get("reason", step.state)), str(error.get("message", "")))
            settled = True
            return task
        except TaskDeadlineExceeded as exc:
            # 等待预算用完：取消远端任务，避免它继续占用资源。
            step.polls = client.last_polls
            final = await self._cancel(client, str(exc))
            step.state = (final or {}).get("status", {}).get("state", "canceled")
            settled = True
            raise StepError("deadline_exceeded", f"技能 {skill_id} 未在预算内结束") from exc
        except A2AError as exc:
            # 错误响应用状态码作原因（如 http_401），便于调用方区分认证、权限与协议问题。
            reason = f"http_{exc.http_status}" if exc.http_status >= 400 else type(exc).__name__
            raise StepError(reason, str(exc)) from exc
        except TransportError as exc:
            raise StepError(type(exc).__name__, str(exc)) from exc
        finally:
            # 协程被取消或轮询异常时任务可能仍在远端运行，保留记录交给 run() 的 finally 清理；
            # 只有确认进入终态、或取消请求已完成，才从活动列表中移除。
            if task_id is not None and settled:
                self._active.remove((client, task_id))
            step.elapsed_ms = int((time.monotonic() - started) * 1000)

    @staticmethod
    async def _artifact_data(report: CoordinatorReport, client: A2AClient, task: dict[str, Any]) -> list[dict[str, Any]]:
        """取出任务的产物数据。下载失败（过大、摘要不符）记在当前步骤上，而不是发现阶段。"""
        try:
            return await client.artifacts(task)
        except A2AError as exc:
            reason = f"http_{exc.http_status}" if exc.http_status >= 400 else type(exc).__name__
            raise StepError(reason, str(exc)) from exc
        except TransportError as exc:
            raise StepError(type(exc).__name__, str(exc)) from exc

    async def _cancel(self, client: A2AClient, task_id: str) -> dict[str, Any] | None:
        """取消任务；若服务端回答「不可取消」，说明任务刚进入终态，改为读取最终状态。"""
        try:
            return await client.cancel_task(task_id)
        except A2AError as exc:
            if exc.code == TASK_NOT_CANCELABLE:
                return await client.get_task(task_id)
            raise

    async def _cancel_active(self) -> None:
        for client, task_id in list(self._active):
            try:
                await self._cancel(client, task_id)
            except (A2AError, TransportError):
                pass  # 取消是尽力而为：失败时任务会在服务端自己的处理时限内结束
        self._active.clear()

    @staticmethod
    def _apply_failure(report: CoordinatorReport, exc: StepError) -> None:
        """把失败写入报告：B 阶段失败为 failed，C 阶段失败为 partial（比赛清单仍然可用）。"""
        if report.steps:
            report.steps[-1].error = exc.reason
        else:
            # 能力检查发生在任何业务步骤登记之前，失败时还没有 steps[-1] 可写。
            report.steps.append(Step(service="agent-card", skill_id="discover", error=exc.reason))
        report.status = "failed" if report.contests is None else "partial"
        report.error = f"{exc.reason}: {exc.detail}" if exc.detail else exc.reason
