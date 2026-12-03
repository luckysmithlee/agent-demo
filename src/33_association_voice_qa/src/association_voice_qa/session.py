"""管理本地会话里的审批、停止与工具状态，录音只在待审批时留在内存。"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from threading import Event, Lock, Thread
from uuid import uuid4

from .qa import QueryAnswer, query_question
from .voice import VoiceError, transcribe_audio, validate_audio

ACTIVE = {"pending_approval", "running"}
TOOL_DETAILS = {
    "query_activities": "读取本地公开活动样例",
    "query_venues": "读取本地场地登记",
    "query_policy": "读取本地协会制度",
}


class SessionError(ValueError):
    """请求无法执行时返回面向用户的说明和对应 HTTP 状态码。"""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class ToolFeedback:
    """面板显示的一次工具调用及其当前状态。"""

    name: str
    status: str
    detail: str


@dataclass
class Turn:
    """保存文本或录音文件名，并将审批、工具和结果绑定到同一轮。"""

    input: str
    status: str = "running"
    id: str = field(default_factory=lambda: uuid4().hex)
    transcript: str | None = None
    answer: str | None = None
    error: str | None = None
    tools: list[ToolFeedback] = field(default_factory=list)
    approval: dict | None = None
    audio: bytes | None = None
    cancelled: Event = field(default_factory=Event)

    def snapshot(self) -> dict:
        """只输出面板所需字段，录音和取消信号留在服务端。"""
        return {
            "id": self.id,
            "input": self.input,
            "transcript": self.transcript,
            "answer": self.answer,
            "status": self.status,
            "error": self.error,
            "tools": [asdict(tool) for tool in self.tools],
            "approval": self.approval.copy() if self.approval else None,
        }


@dataclass
class Session:
    """一个独立的会话。实体引用与历史显示分开保存。"""

    id: str = field(default_factory=lambda: uuid4().hex)
    turns: list[Turn] = field(default_factory=list)
    previous: QueryAnswer | None = None

    def snapshot(self) -> dict:
        return {"id": self.id, "turns": [turn.snapshot() for turn in self.turns]}


class SessionStore:
    """每个会话最多执行一轮。互斥锁让审批、停止和异步结果只有一个生效顺序。"""

    def __init__(self, *, recognize: Callable[[str, bytes, Event], str] = transcribe_audio) -> None:
        self._sessions: dict[str, Session] = {}
        self._lock = Lock()
        self._recognize = recognize

    def create(self) -> dict:
        """创建有独立对话上下文的会话，返回可在同一浏览器标签内复用的 ID。"""
        with self._lock:
            session = Session()
            self._sessions[session.id] = session
            return session.snapshot()

    def snapshot(self, session_id: str) -> dict:
        with self._lock:
            return self._get(session_id).snapshot()

    def _get(self, session_id: str) -> Session:
        try:
            return self._sessions[session_id]
        except KeyError:
            raise SessionError(404, "会话已失效，请新建会话。") from None

    def _append(self, session: Session, turn: Turn) -> None:
        if session.turns and session.turns[-1].status in ACTIVE:
            raise SessionError(409, "上一轮尚未结束，请先等待或打断。")
        session.turns.append(turn)

    def start_text(self, session_id: str, text: str) -> dict:
        """启动本地读取，返回供面板跟踪的运行快照。"""
        if not isinstance(text, str) or not 0 < len(text.strip()) <= 500:
            raise SessionError(400, "请输入 1 至 500 字的问题。")
        with self._lock:
            session = self._get(session_id)
            turn = Turn(text.strip())
            self._append(session, turn)
            snapshot = session.snapshot()
        Thread(target=self._run, args=(session, turn, None), daemon=True).start()
        return snapshot

    def start_audio(self, session_id: str, filename: str, audio: bytes) -> dict:
        """验证并暂存录音。只有当前轮批准后才创建转写线程。"""
        try:
            validate_audio(filename, len(audio))
        except VoiceError as error:
            raise SessionError(400, str(error)) from error
        with self._lock:
            session = self._get(session_id)
            self._append(session, Turn(
                filename, "pending_approval", audio=audio,
                approval={
                    "action": "发送录音以转成问题文本",
                    "destination": "api.openai.com",
                    "filename": filename,
                    "size": len(audio),
                },
                tools=[ToolFeedback("transcribe_audio", "pending_approval", "等待批准发送录音")],
            ))
            return session.snapshot()

    def decide(self, session_id: str, turn_id: str, action: str) -> dict:
        """处理这一轮的批准、拒绝或打断。过期决定返回冲突，避免重发录音。"""
        with self._lock:
            session = self._get(session_id)
            turn = next((item for item in session.turns if item.id == turn_id), None)
            if turn is None:
                raise SessionError(404, "找不到这一轮对话。")
            if action not in {"approve", "reject", "cancel"}:
                raise SessionError(400, "无法识别审批操作。")
            allowed = ACTIVE if action == "cancel" else {"pending_approval"}
            if turn.status not in allowed:
                raise SessionError(409, "这一轮已处理，请刷新状态。")

            audio = turn.audio
            turn.audio = None
            if action == "approve":
                turn.status = "running"
                turn.tools[-1].status = "running"
                turn.tools[-1].detail = "已批准，正在转写录音"
            else:
                pending = turn.status == "pending_approval"
                turn.status = "rejected" if action == "reject" else "cancelled"
                turn.cancelled.set()
                self._finish_tool(turn, turn.status, "录音未发送" if pending else "工具已停止等待")
            snapshot = session.snapshot()
        if action == "approve":
            Thread(target=self._run, args=(session, turn, audio), daemon=True).start()
        return snapshot

    @staticmethod
    def _finish_tool(turn: Turn, status: str, detail: str | None = None) -> None:
        if turn.tools and turn.tools[-1].status in ACTIVE:
            turn.tools[-1].status = status
            if detail:
                turn.tools[-1].detail = detail

    def _begin_tool(self, turn: Turn, name: str) -> None:
        with self._lock:
            if not turn.cancelled.is_set():
                turn.tools.append(ToolFeedback(name, "running", TOOL_DETAILS[name]))

    def _run(self, session: Session, turn: Turn, audio: bytes | None) -> None:
        try:
            if turn.cancelled.is_set():
                return
            question = turn.input
            if audio is not None:
                question = self._recognize(turn.input, audio, turn.cancelled)
                with self._lock:
                    if turn.cancelled.is_set():
                        return
                    turn.transcript = question
                    self._finish_tool(turn, "completed", "录音转写完成")
            # 锁外执行查询和网络操作，停止请求不需要等待工具返回。
            with self._lock:
                previous = session.previous
            answer = query_question(question, previous=previous, begin_tool=lambda name: self._begin_tool(turn, name))
            with self._lock:
                if turn.cancelled.is_set():
                    return
                self._finish_tool(turn, "completed")
                if turn.tools and turn.tools[-1].name in TOOL_DETAILS:
                    session.previous = answer
                turn.answer = answer.text
                turn.status = "completed"
        except VoiceError as error:
            self._fail(turn, str(error))
        except Exception:
            logging.exception("本地问答执行失败")
            self._fail(turn, "本地查询失败，请重试。")

    def _fail(self, turn: Turn, message: str) -> None:
        with self._lock:
            if not turn.cancelled.is_set():
                turn.error = message
                turn.status = "failed"
                self._finish_tool(turn, "failed", message)
