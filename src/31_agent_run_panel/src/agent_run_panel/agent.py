"""脚本化的 Agent 工作线程。

工作线程按计划推进：更新 plan/todo、流式输出消息、调用工具。危险工具在
执行前进入审批门阻塞；每个检查点都检查取消标志，让取消尽快生效。
"""

from __future__ import annotations

import json
import threading

from . import events as ev
from .approvals import RunCancelled
from .state import estimate_cost
from .tools import DANGEROUS, TOOLS, channel_attendance, compute_stats

DEFAULT_TASK = "分析活动报名数据并生成复盘报告"
STATS_CODE = "import csv; rows = list(csv.DictReader(open('data/registrations.csv'))); ..."

PLAN = (
    {"id": "collect", "title": "收集资料", "status": "pending"},
    {"id": "analyze", "title": "分析报名数据", "status": "pending"},
    {"id": "write", "title": "撰写复盘报告", "status": "pending"},
    {"id": "review", "title": "自检并交付", "status": "pending"},
)
TODO = (
    {"id": "t1", "title": "列出 data/ 目录", "status": "pending"},
    {"id": "t2", "title": "读取 registrations.csv", "status": "pending"},
    {"id": "t3", "title": "运行统计脚本", "status": "pending"},
    {"id": "t4", "title": "写入 report.md", "status": "pending"},
    {"id": "t5", "title": "写入 stats.json", "status": "pending"},
    {"id": "t6", "title": "核对产物并总结", "status": "pending"},
)


class RunContext:
    """工作线程使用的事件发射器：每个方法对应一类事件，并在各处检查取消。"""

    def __init__(self, store, run_id: str, cancel_event: threading.Event, delay_scale: float) -> None:
        self.store = store
        self.run_id = run_id
        self.cancel_event = cancel_event
        self.delay_scale = delay_scale
        self.turn = 0
        self.input_tokens = 0
        self.output_tokens = 0

    def _emit(self, kind: str, **data) -> None:
        self.store.emit(self.run_id, kind, **data)

    def checkpoint(self) -> None:
        """检查点：已请求取消时抛出，工作线程随即退出。"""
        if self.cancel_event.is_set():
            raise RunCancelled()

    def sleep(self, seconds: float) -> None:
        """可被取消打断的睡眠：用 Event.wait 代替 time.sleep，取消请求会立即唤醒。"""
        if self.cancel_event.wait(seconds * self.delay_scale):
            raise RunCancelled()

    def set_plan(self, step_id: str, status: str) -> None:
        self._emit(ev.PLAN_UPDATED, step_id=step_id, status=status)

    def set_todo(self, todo_id: str, status: str) -> None:
        self._emit(ev.TODO_UPDATED, todo_id=todo_id, status=status)

    def say(self, text: str) -> None:
        """流式输出一条助手消息。"""
        self.checkpoint()
        self.turn += 1
        message_id = self.store.next_message_id(self.run_id)
        self._emit(ev.MESSAGE_START, message_id=message_id, role="assistant")
        for start in range(0, len(text), 4):
            self.sleep(0.04)
            self._emit(ev.MESSAGE_DELTA, message_id=message_id, text=text[start : start + 4])
        self._emit(ev.MESSAGE_END, message_id=message_id)
        self.add_cost(input_tokens=160 + 40 * self.turn, output_tokens=max(1, len(text) // 2))

    def call_tool(self, name: str, args: dict) -> str | None:
        """执行一个工具并返回完整输出；被拒绝或参数无效时返回 None。

        危险工具先在审批门上阻塞。审批线程发出 approval_resolved 后本线程才继续，
        这就是面板上“审批真正暂停”的实现。
        """
        self.checkpoint()
        tool = TOOLS[name]
        call_id = self.store.next_tool_call_id(self.run_id)
        requested_at = self.store.now_ms()
        self._emit(ev.TOOL_CALL_START, tool_call_id=call_id, name=name, args=args, risk=tool.risk)
        executed_at = requested_at
        try:
            if tool.risk == DANGEROUS:
                gate = self.store.open_approval(self.run_id, call_id, name, args, tool.reason)
                decision = gate.wait()  # 真正的暂停点：线程在此阻塞，直到审批或取消
                if not decision.approve:
                    self._end_call(call_id, "rejected", self.store.now_ms(), 0)
                    return None
                if decision.edited:
                    args = decision.args or {}
                executed_at = self.store.now_ms()  # 审批等待不计入执行时长
            error = tool.validate(args)
            if error:
                self._emit(ev.TOOL_CALL_DELTA, tool_call_id=call_id, text=f"参数校验失败：{error}\n")
                self._end_call(call_id, "error", executed_at, executed_at - requested_at)
                return None
            output = ""
            for chunk in tool.run(args):
                self.sleep(0.25)
                self._emit(ev.TOOL_CALL_DELTA, tool_call_id=call_id, text=chunk)
                output += chunk
            if tool.effect is not None:
                tool.effect(self, args)
            self._end_call(call_id, "success", executed_at, executed_at - requested_at)
            self.add_cost(input_tokens=60 + len(json.dumps(args, ensure_ascii=False)) // 4, output_tokens=len(output) // 3)
            return output
        except RunCancelled:
            self._end_call(call_id, "cancelled", executed_at, executed_at - requested_at)
            raise

    def _end_call(self, call_id: str, status: str, started_at: int, wait_ms: int) -> None:
        """wait_ms 是等待人工审批的时间，duration_ms 是工具自身的执行时间。"""
        self._emit(
            ev.TOOL_CALL_END,
            tool_call_id=call_id,
            status=status,
            duration_ms=self.store.now_ms() - started_at,
            wait_ms=wait_ms,
        )

    def add_cost(self, *, input_tokens: int, output_tokens: int) -> None:
        """累计 token 并发出费用事件。"""
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self._emit(
            ev.COST_UPDATED,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            usd=estimate_cost(self.input_tokens, self.output_tokens),
        )


def _channel_suggestions() -> list[str]:
    """按实际签到率给出建议，避免把高签到渠道和低签到渠道写反。"""
    stats = channel_attendance()
    if not stats:
        return []
    rates = {channel: checked / total for channel, (checked, total) in stats.items()}
    best, worst = max(rates.values()), min(rates.values())
    if best == worst:
        ratio = next(iter(stats.values()))
        return [f"各渠道签到率接近（{ratio[0]}/{ratio[1]}），可统一复用现有邀约方式并继续观察。"]

    highs = [channel for channel, rate in rates.items() if rate == best]
    lows = [channel for channel, rate in rates.items() if rate == worst]
    best_checked, best_total = stats[highs[0]]
    worst_checked, worst_total = stats[lows[0]]
    return [
        f"{'、'.join(highs)}渠道签到率最高（{best_checked}/{best_total}），可优先复用其邀约方式。",
        f"{'、'.join(lows)}渠道签到率较低（{worst_checked}/{worst_total}），建议活动前一天定向提醒并确认跟进。",
    ]


def build_report(stats: dict | None) -> str:
    """根据统计结果生成 Markdown 报告；统计被拒绝时说明数据缺失。"""
    lines = ["# 活动复盘报告", "", "## 概况"]
    if stats is None:
        lines.append("本期共 8 条报名记录；统计脚本未执行，报告缺少定量数据。")
        return "\n".join(lines) + "\n"
    lines.append(f"本期共 {stats['total']} 条报名记录，{stats['checked_in']} 人签到，出席率 {stats['attendance_rate']:.1f}%。")
    lines += ["", "## 渠道分布"]
    lines += [f"- {channel}：{count} 人" for channel, count in stats["channels"].items()]
    lines += ["", "## 改进建议"]
    lines += [f"- {item}" for item in _channel_suggestions()]
    return "\n".join(lines) + "\n"


def run_script(ctx: RunContext) -> None:
    """模拟模型的决策序列：收集、分析、写入、交付。每一步都可能被取消或拒绝。"""
    ctx.say("我先看一下 data/ 目录里有哪些资料。")
    ctx.set_plan("collect", "running")
    ctx.set_todo("t1", "in_progress")
    ctx.call_tool("list_files", {"path": "data/"})
    ctx.set_todo("t1", "done")

    ctx.set_todo("t2", "in_progress")
    ctx.call_tool("read_file", {"path": "data/registrations.csv"})
    ctx.set_todo("t2", "done")
    ctx.set_plan("collect", "done")

    ctx.set_plan("analyze", "running")
    ctx.set_todo("t3", "in_progress")
    stats = compute_stats()
    ctx.say(
        f"共读到 {stats['total']} 条报名记录，其中 {stats['checked_in']} 条已签到。"
        "接下来运行统计脚本，计算出席率和渠道分布。"
    )
    ran = ctx.call_tool("run_python", {"code": STATS_CODE}) is not None
    ctx.set_todo("t3", "done" if ran else "skipped")
    if not ran:
        ctx.say("统计脚本没有执行，报告将缺少定量数据。")
    ctx.set_plan("analyze", "done")

    ctx.set_plan("write", "running")
    ctx.set_todo("t4", "in_progress")
    ctx.say("开始撰写复盘报告，并把统计结果一并保存。")
    written = ctx.call_tool("write_file", {"path": "report.md", "content": build_report(stats if ran else None)}) is not None
    ctx.set_todo("t4", "done" if written else "skipped")

    ctx.set_todo("t5", "in_progress")
    written = False
    if ran:
        payload = json.dumps(stats, ensure_ascii=False, indent=2)
        written = ctx.call_tool("write_file", {"path": "stats.json", "content": payload}) is not None
    ctx.set_todo("t5", "done" if written else "skipped")
    ctx.set_plan("write", "done")

    ctx.set_plan("review", "running")
    ctx.set_todo("t6", "in_progress")
    names = ctx.store.artifact_names(ctx.run_id)
    if names:
        summary = f"任务完成。已生成 {', '.join(names)}。"
        if ran:
            summary += f"要点：出席率 {stats['attendance_rate']:.1f}%，公众号和朋友圈各占 3 人。"
        else:
            summary += "统计脚本未执行，报告缺少定量数据。"
    else:
        summary = "任务完成，但没有写入任何文件：写入被拒绝或参数无效。"
    ctx.say(summary)
    ctx.set_todo("t6", "done")
    ctx.set_plan("review", "done")


class AgentWorker(threading.Thread):
    """执行 run_script 的线程。终态事件由本线程发出，发出后线程随即退出。"""

    def __init__(self, store, run_id: str, cancel_event: threading.Event, *, delay_scale: float = 1.0) -> None:
        super().__init__(name=f"agent-worker-{run_id[:8]}", daemon=True)
        self.store = store
        self.run_id = run_id
        self.ctx = RunContext(store, run_id, cancel_event, delay_scale)

    def run(self) -> None:
        try:
            run_script(self.ctx)
        except RunCancelled:
            self.store.emit(self.run_id, ev.RUN_CANCELLED)
        except Exception as exc:  # 脚本异常：记录失败终态，不让线程静默退出
            self.store.emit(self.run_id, ev.RUN_FAILED, error=f"{type(exc).__name__}: {exc}")
        else:
            # 最后一步脚本执行完到线程退出之间仍可能收到取消：由 store 在同一把锁内裁决终态。
            self.store.finish_run(self.run_id, self.ctx.cancel_event)
