"""SQLite 队列、状态机、审批和 Trace 共用一个事务边界。"""

import json
import sqlite3
from contextlib import closing, contextmanager
from math import isfinite
from pathlib import Path
from time import sleep, time
from uuid import uuid4


TRANSITIONS = {
    "PENDING": {"RUNNING", "CANCELED"},
    "RUNNING": {"WAITING_APPROVAL", "RETRYING", "COMPLETED", "FAILED", "CANCELED"},
    "WAITING_APPROVAL": {"PENDING", "CANCELED"},
    "RETRYING": {"RUNNING", "CANCELED"},
    "COMPLETED": set(),
    "FAILED": set(),
    "CANCELED": set(),
}
MAX_ATTEMPTS = 5
SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    key TEXT UNIQUE,
    task TEXT NOT NULL,
    status TEXT NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 0,
    available_at REAL NOT NULL,
    lease_until REAL,
    result TEXT,
    error TEXT,
    approval TEXT
);
CREATE INDEX IF NOT EXISTS runs_queue ON runs(status, available_at, lease_until);
CREATE TABLE IF NOT EXISTS events (
    run_id TEXT NOT NULL REFERENCES runs(id),
    seq INTEGER NOT NULL,
    at REAL NOT NULL,
    event TEXT NOT NULL,
    data TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);
CREATE TABLE IF NOT EXISTS artifacts (
    run_id TEXT PRIMARY KEY REFERENCES runs(id),
    path TEXT NOT NULL,
    content TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memory (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
INSERT OR IGNORE INTO memory(key, value) VALUES ('language', 'zh-CN');
"""


class NotFound(LookupError):
    """运行或当前审批申请不存在。"""


class Conflict(ValueError):
    """当前状态拒绝该转换、审批决定或幂等键复用。"""


class LeaseLost(RuntimeError):
    """Worker 的租约已过期，或本次 attempt 已不是持有者。"""


class Store:
    """使用本机持久化 DB。每次调用使用独立连接，API 和 Worker 可以分进程启动。"""

    def __init__(self, path: str | Path, *, lease_seconds: float = 5):
        if str(path) == ":memory:" or not isfinite(lease_seconds) or lease_seconds <= 0:
            raise ValueError("队列需要文件数据库和正数租约时长。")
        self.path = Path(path).absolute()
        self.lease_seconds = lease_seconds
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(5):
            try:
                with closing(sqlite3.connect(self.path, timeout=0.25)) as db:
                    db.execute("PRAGMA journal_mode=WAL")
                    db.executescript(f"BEGIN IMMEDIATE;\n{SCHEMA}\nCOMMIT;")
                break
            except sqlite3.OperationalError as exc:
                # 首次切换 WAL 时，SQLite 可能立即返回锁冲突，不等待连接忙超时。
                if attempt == 4 or not str(exc).startswith(("database is locked", "database table is locked")):
                    raise
                sleep(0.02 * 2**attempt)

    def _connect(self) -> sqlite3.Connection:
        # 卷暂时失联时返回连接错误，避免 SQLite 在原路径下悄悄创建空库。
        db = sqlite3.connect(f"{self.path.as_uri()}?mode=rw", uri=True, timeout=0.25)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @contextmanager
    def _write(self):
        # 提前拿写锁，使读状态、校验和写入处于同一个串行事务。
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def _get(db: sqlite3.Connection, run_id: str) -> sqlite3.Row:
        row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise NotFound("运行不存在。")
        return row

    @staticmethod
    def _view(row: sqlite3.Row) -> dict:
        values = {key: row[key] for key in ("id", "status", "attempt", "error")}
        for key in ("task", "result", "approval"):
            values[key] = json.loads(row[key]) if row[key] is not None else None
        return values

    @staticmethod
    def _event(db: sqlite3.Connection, run_id: str, event: str, **fields) -> None:
        db.execute(
            "INSERT INTO events SELECT ?, COALESCE(MAX(seq), 0) + 1, ?, ?, ? FROM events WHERE run_id=?",
            (run_id, time(), event, json.dumps(fields, ensure_ascii=False), run_id),
        )

    def _move(self, db: sqlite3.Connection, row: sqlite3.Row, status: str, **updates) -> dict:
        old = row["status"]
        if status not in TRANSITIONS[old]:
            raise Conflict(f"不能从 {old} 转到 {status}。")
        values = dict(row) | {"status": status, "lease_until": None} | updates
        db.execute(
            """UPDATE runs SET status=:status, attempt=:attempt, available_at=:available_at,
            lease_until=:lease_until, result=:result, error=:error, approval=:approval WHERE id=:id""",
            values,
        )
        self._event(
            db, row["id"], "state_changed", stage="run", previous=old, status=status,
            attempt=values["attempt"], error=values["error"],
        )
        return self._view(self._get(db, row["id"]))

    def _leased(self, db: sqlite3.Connection, run_id: str, attempt: int) -> sqlite3.Row:
        row = self._get(db, run_id)
        if row["status"] != "RUNNING" or row["attempt"] != attempt or row["lease_until"] <= time():
            raise LeaseLost("Worker 租约已失效。")
        return row

    def create(self, task: dict, *, key: str | None = None) -> dict:
        """创建待处理任务。相同键和任务可重放，不同任务复用键会冲突。"""
        payload = json.dumps(task, ensure_ascii=False, sort_keys=True)
        with self._write() as db:
            if key is not None:
                existing = db.execute("SELECT * FROM runs WHERE key=?", (key,)).fetchone()
                if existing is not None:
                    if existing["task"] != payload:
                        raise Conflict("该幂等键已用于另一项任务。")
                    return self._view(existing)

            run_id = uuid4().hex
            db.execute(
                "INSERT INTO runs(id, key, task, status, available_at) VALUES (?, ?, ?, 'PENDING', ?)",
                (run_id, key, payload, time()),
            )
            self._event(db, run_id, "state_changed", stage="run", previous=None, status="PENDING", attempt=0, error=None)
            return self._view(self._get(db, run_id))

    def get(self, run_id: str) -> dict:
        """读取当前运行快照，不存在时抛出 NotFound。"""
        with closing(self._connect()) as db:
            return self._view(self._get(db, run_id))

    def events(self, run_id: str, after: int = 0) -> list[dict]:
        """从给定的独占序号继续读取同一运行的事件。"""
        with closing(self._connect()) as db:
            self._get(db, run_id)
            rows = db.execute(
                "SELECT seq, at, event, data FROM events WHERE run_id=? AND seq>? ORDER BY seq", (run_id, after),
            )
            return [
                json.loads(row["data"]) | {"run_id": run_id, "seq": row["seq"], "event": row["event"], "at": row["at"]}
                for row in rows
            ]

    def memory(self) -> dict:
        """读取由服务维护的偏好；输入和模型输出都不会写入此表。"""
        with closing(self._connect()) as db:
            return dict(db.execute("SELECT key, value FROM memory"))

    def ping(self) -> None:
        """通过真实状态表验证连接和结构；SQLite 不可用时将异常交给调用方。"""
        with closing(self._connect()) as db:
            db.execute("SELECT id FROM runs LIMIT 1").fetchone()

    def cancel(self, run_id: str) -> dict:
        """取消未结束的运行并使原租约立即失效。"""
        with self._write() as db:
            row = self._get(db, run_id)
            approval = row["approval"]
            if row["status"] == "WAITING_APPROVAL":
                pending = json.loads(approval)
                pending["decision"] = "canceled"
                approval = json.dumps(pending, ensure_ascii=False)
                self._event(db, run_id, "approval_resolved", stage="approval", approval_id=pending["id"],
                            decision="canceled")
            return self._move(db, row, "CANCELED", error="canceled", approval=approval)

    def decide(self, run_id: str, approval_id: str, decision: str) -> dict:
        """绑定原审批动作。批准会重新排队，拒绝会终止，重复决定会冲突。"""
        if decision not in {"approved", "rejected"}:
            raise Conflict("审批决定必须为 approved 或 rejected。")
        with self._write() as db:
            row = self._get(db, run_id)
            approval = json.loads(row["approval"]) if row["approval"] else None
            if approval is None or approval["id"] != approval_id:
                raise NotFound("审批申请不存在。")
            if row["status"] != "WAITING_APPROVAL" or approval["decision"] != "pending":
                raise Conflict("审批已结束。")

            approval["decision"] = decision
            self._event(db, run_id, "approval_resolved", stage="approval", approval_id=approval_id, decision=decision)
            status, error = ("PENDING", None) if decision == "approved" else ("CANCELED", "approval_rejected")
            return self._move(db, row, status, approval=json.dumps(approval, ensure_ascii=False),
                              available_at=time(), error=error)

    def claim(self) -> dict | None:
        """先回收过期租约，再领取一个就绪任务。attempt 是 Worker 持有权的版本。"""
        with self._write() as db:
            now = time()
            expired = db.execute(
                "SELECT * FROM runs WHERE status='RUNNING' AND lease_until<=? ORDER BY lease_until LIMIT 100", (now,),
            ).fetchall()
            for row in expired:
                self._event(db, row["id"], "worker_lease_expired", stage="worker", attempt=row["attempt"])
                status = "FAILED" if row["attempt"] >= MAX_ATTEMPTS else "RETRYING"
                self._move(db, row, status, available_at=now, error="worker_lease_expired")

            row = db.execute(
                "SELECT * FROM runs WHERE status IN ('PENDING','RETRYING') AND available_at<=? ORDER BY available_at, rowid LIMIT 1",
                (now,),
            ).fetchone()
            if row is None:
                return None
            return self._move(db, row, "RUNNING", attempt=row["attempt"] + 1, lease_until=time() + self.lease_seconds,
                              error=None)

    def record(self, run_id: str, attempt: int, event: str, **fields) -> None:
        """在有效租约内追加已经过筛选的业务 Trace。"""
        with self._write() as db:
            self._leased(db, run_id, attempt)
            self._event(db, run_id, event, attempt=attempt, **fields)

    def transition(self, run_id: str, attempt: int, status: str, *, result: dict | None = None,
                   error: str | None = None, approval: dict | None = None, artifact: dict | None = None,
                   delay: float = 0, failure_stage: str | None = None) -> dict:
        """推进 Worker 状态；批准的虚拟产物和完成回执同事务写入。"""
        with self._write() as db:
            row = self._leased(db, run_id, attempt)
            if status == "RETRYING" and attempt >= MAX_ATTEMPTS:
                status = "FAILED"
            if failure_stage is not None:
                if status not in {"RETRYING", "FAILED"}:
                    raise Conflict("失败阶段只能随重试或失败状态记录。")
                event = "retry_scheduled" if status == "RETRYING" else "run_failed"
                self._event(db, run_id, event, stage=failure_stage, reason=error, attempt=attempt)
            current = json.loads(row["approval"]) if row["approval"] else None
            if status == "WAITING_APPROVAL":
                if (current is not None or not isinstance(approval, dict) or approval.get("decision") != "pending"
                        or not isinstance(approval.get("id"), str) or not approval["id"]
                        or not isinstance(approval.get("action"), dict)
                        or set(approval["action"]) != {"path", "content"}
                        or not all(isinstance(value, str) for value in approval["action"].values())):
                    raise Conflict("必须为此次等待保存一份完整的新审批申请。")
                task = json.loads(row["task"])
                if task.get("operation") != "write_report" or task.get("path") != approval["action"]["path"]:
                    raise Conflict("审批动作必须与原始写入任务绑定。")
                self._event(db, run_id, "approval_requested", stage="approval", approval_id=approval["id"], attempt=attempt)
            elif approval is not None:
                raise Conflict("审批申请只在等待状态创建。")

            approved_action = current["action"] if current and current["decision"] == "approved" else None
            if artifact is not None or (status == "COMPLETED" and approved_action is not None):
                if status != "COMPLETED" or artifact is None or artifact != approved_action:
                    raise Conflict("只能完成与已批准动作一致的写入。")
                db.execute("INSERT INTO artifacts(run_id, path, content) VALUES (?, ?, ?)",
                           (run_id, artifact["path"], artifact["content"]))
                self._event(db, run_id, "artifact_written", stage="tool", approval_id=current["id"], attempt=attempt)
                self._event(
                    db, run_id, "tool_finished", stage="tool", tool="write_report", status="ok",
                    call_id=f"{attempt}:write_report", approval_id=current["id"], attempt=attempt,
                )

            return self._move(db, row, status, result=json.dumps(result, ensure_ascii=False) if result is not None else None,
                              error=error, approval=json.dumps(approval, ensure_ascii=False) if approval else row["approval"],
                              available_at=time() + delay if status == "RETRYING" else row["available_at"])
