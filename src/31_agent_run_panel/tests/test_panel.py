"""验证五条验收：工具调用实时显示、审批真正暂停、刷新不丢 run、取消后 worker 停止、完成后产物可下载。

store 级用例直接驱动 RunStore，HTTP 级用例在随机端口上启动 PanelServer，
用 urllib 和后台线程读取 SSE 流。
"""

import http.client
import json
import socket
import threading
import time
import urllib.error
import urllib.request

import pytest

from agent_run_panel import (
    NoPendingApprovalError,
    NotCancellableError,
    PanelServer,
    RunActiveError,
    RunNotFound,
    RunState,
    RunStore,
)

TASK = "分析活动报名数据并生成复盘报告"


def wait_until(predicate, timeout: float = 5.0):
    """轮询直到 predicate 返回真值，超时抛 AssertionError。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError("等待条件超时")


@pytest.fixture
def store():
    return RunStore(delay_scale=0.01)


def start(store: RunStore) -> str:
    return store.create_run(TASK).run_id


def approve_all(store: RunStore, run_id: str, pending: dict) -> None:
    store.resolve_approval(run_id, "approve", tool_call_id=pending["tool_call_id"])


def finish(store: RunStore, run_id: str, decide=approve_all) -> dict:
    """循环处理审批直到运行结束，返回终态快照。"""
    while True:
        store.wait_for(run_id, lambda s: s.pending_approval is not None)
        snapshot = store.snapshot(run_id)
        if snapshot["status"] != "waiting_approval":
            return snapshot
        decide(store, run_id, snapshot["pending_approval"])


# ---------- store 级 ----------


def test_tool_calls_stream_while_run_is_active(store):
    """工具输出分块到达，第一个工具结束的时候运行还在进行中。"""
    run_id = start(store)
    store.wait_for(run_id, lambda s: any(c["status"] == "success" for c in s.tool_calls))
    snapshot = store.snapshot(run_id)
    assert snapshot["status"] == "running"
    assert snapshot["tool_calls"][0]["name"] == "list_files"
    assert snapshot["tool_calls"][0]["output"].startswith("data/registrations.csv")
    kinds = [e["type"] for e in store.events_after(run_id)]
    assert "tool_call_delta" in kinds[: kinds.index("tool_call_end")]
    store.cancel(run_id)


def test_approval_pauses_worker_until_resolved(store):
    """等待审批期间没有任何新事件；批准后工具才继续执行。"""
    run_id = start(store)
    store.wait_for(run_id, lambda s: s.status == "waiting_approval")
    assert store.snapshot(run_id)["pending_approval"]["name"] == "run_python"
    paused = len(store.events_after(run_id))
    time.sleep(0.3)
    assert len(store.events_after(run_id)) == paused

    pending = store.snapshot(run_id)["pending_approval"]
    store.resolve_approval(run_id, "approve", tool_call_id=pending["tool_call_id"])
    final = finish(store, run_id)
    assert final["status"] == "completed"
    events = store.events_after(run_id)
    resolved_at = next(e["id"] for e in events if e["type"] == "approval_resolved")
    first_output = next(
        e["id"] for e in events if e["type"] == "tool_call_delta" and e["tool_call_id"] == "tc-3"
    )
    assert first_output > resolved_at


def test_cancel_stops_worker_and_releases_slot(store):
    """取消后工作线程退出、不再产生事件，并且可以开始新的运行。"""
    run_id = start(store)
    store.wait_for(run_id, lambda s: any(c["status"] == "success" for c in s.tool_calls))
    worker = store.record(run_id).worker
    store.cancel(run_id)
    assert store.snapshot(run_id)["status"] == "cancelling"
    worker.join(3)
    snapshot = store.snapshot(run_id)
    assert not worker.is_alive()
    assert snapshot["worker_alive"] is False
    assert snapshot["status"] == "cancelled"
    events = store.events_after(run_id)
    assert events[-1]["type"] == "run_cancelled"
    time.sleep(0.2)
    assert len(store.events_after(run_id)) == len(events)
    with pytest.raises(NotCancellableError):
        store.cancel(run_id)
    assert start(store) != run_id


def test_cancel_while_waiting_approval(store):
    """在审批门上阻塞时取消：工作线程被唤醒并退出，审批入口随之关闭。"""
    run_id = start(store)
    store.wait_for(run_id, lambda s: s.status == "waiting_approval")
    worker = store.record(run_id).worker
    store.cancel(run_id)
    worker.join(3)
    snapshot = store.snapshot(run_id)
    assert snapshot["status"] == "cancelled"
    assert snapshot["pending_approval"] is None
    assert snapshot["tool_calls"][-1]["status"] == "cancelled"
    with pytest.raises(NoPendingApprovalError):
        store.resolve_approval(run_id, "approve", tool_call_id="tc-3")


def test_reject_skips_tool_and_completes(store):
    run_id = start(store)
    final = finish(store, run_id, lambda s, r, p: s.resolve_approval(r, "reject", tool_call_id=p["tool_call_id"]))
    assert final["status"] == "completed"
    assert {c["name"]: c["status"] for c in final["tool_calls"]} == {
        "list_files": "success",
        "read_file": "success",
        "run_python": "rejected",
        "write_file": "rejected",
    }
    assert final["artifacts"] == []
    assert [t["status"] for t in final["todo"]] == ["done", "done", "skipped", "skipped", "skipped", "done"]


def test_edit_action_runs_tool_with_edited_args(store):
    """Edit Action 修改后的参数才是最终执行的参数，产物也随之改变。"""

    def decide(store, run_id, pending):
        if pending["name"] == "write_file" and pending["args"]["path"] == "report.md":
            edited = {**pending["args"], "path": "summary.md", "content": "# 改过的报告\n"}
            store.resolve_approval(run_id, "approve", edited, tool_call_id=pending["tool_call_id"])
        else:
            store.resolve_approval(run_id, "approve", tool_call_id=pending["tool_call_id"])

    run_id = start(store)
    final = finish(store, run_id, decide)
    report = final["tool_calls"][3]
    assert report["edited"] is True
    assert report["args"]["path"] == "summary.md"
    assert [a["name"] for a in final["artifacts"]] == ["summary.md", "stats.json"]
    assert store.get_artifact(run_id, "summary.md").content.decode("utf-8") == "# 改过的报告\n"
    resolved = [e for e in store.events_after(run_id) if e["type"] == "approval_resolved" and e["edited"]]
    assert resolved[0]["args"]["path"] == "summary.md"


def test_invalid_edited_args_fail_validation(store):
    """Edit Action 提交不安全的路径：工具以 error 结束，不会产生产物。"""

    def decide(store, run_id, pending):
        if pending["name"] == "write_file":
            store.resolve_approval(
                run_id, "approve", {"path": "../etc/passwd", "content": "x"}, tool_call_id=pending["tool_call_id"],
            )
        else:
            store.resolve_approval(run_id, "approve", tool_call_id=pending["tool_call_id"])

    run_id = start(store)
    final = finish(store, run_id, decide)
    writes = [c for c in final["tool_calls"] if c["name"] == "write_file"]
    assert writes and all(c["status"] == "error" for c in writes)
    assert "参数校验失败" in writes[0]["output"]
    assert final["artifacts"] == []


def test_snapshot_equals_replay(store):
    """快照与按顺序重放事件得到的状态一致，这是刷新页面能恢复现场的前提。"""
    run_id = start(store)
    final = finish(store, run_id)
    replayed = RunState(run_id=run_id)
    for event in store.events_after(run_id):
        replayed.apply(event)
    assert replayed.snapshot() == {k: v for k, v in final.items() if k not in ("worker_alive", "event_count")}


def test_run_guards(store):
    run_id = start(store)
    with pytest.raises(RunActiveError):
        store.create_run("另一个任务")
    with pytest.raises(ValueError):
        store.create_run("   ")
    with pytest.raises(RunNotFound):
        store.snapshot("deadbeef0000")
    store.cancel(run_id)


# ---------- HTTP 级 ----------


@pytest.fixture
def server():
    store = RunStore(delay_scale=0.01)
    server = PanelServer(("127.0.0.1", 0), store)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def url(server, path: str) -> str:
    return f"http://127.0.0.1:{server.server_address[1]}{path}"


def request(server, method, path, body=None, headers=None):
    """返回 (状态码, 响应头, 解析后的 JSON)。"""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url(server, path), data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})}
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            raw = resp.read()
            return resp.status, dict(resp.headers), json.loads(raw) if raw else None
    except urllib.error.HTTPError as err:
        raw = err.read()
        return err.code, dict(err.headers), json.loads(raw) if raw else None


def download(server, path):
    """返回 (状态码, 响应头, 字节内容)。"""
    try:
        with urllib.request.urlopen(url(server, path), timeout=5) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), err.read()


class SSEClient:
    """后台线程读取 SSE 流，把 data 行解析成事件列表。"""

    def __init__(self, server, run_id: str, last_event_id: int | None = None):
        self.conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        headers = {"Last-Event-ID": str(last_event_id)} if last_event_id else {}
        self.conn.request("GET", f"/api/runs/{run_id}/events", headers=headers)
        self.resp = self.conn.getresponse()
        self.events: list[dict] = []
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        try:
            for raw in self.resp:
                line = raw.decode("utf-8").strip()
                if line.startswith("data: "):
                    self.events.append(json.loads(line[6:]))
        except Exception:  # 连接被关闭，读线程退出
            pass

    def close(self):
        # 关闭响应对象会等待读线程持有的文件锁，这里直接关闭套接字唤醒阻塞的 readline
        if self.conn.sock is not None:
            self.conn.sock.shutdown(socket.SHUT_RDWR)
        self.conn.close()


def create_run(server) -> str:
    status, _, body = request(server, "POST", "/api/runs", {"task": TASK})
    assert status == 201
    return body["run_id"]


def resolve(server, run_id: str, decision: str = "approve", **extra):
    """带当前 tool_call_id 提交审批；没有待审批项时用一个已过期的编号验证冲突分支。"""
    pending = server.store.snapshot(run_id)["pending_approval"] or {}
    body = {"decision": decision, "tool_call_id": pending.get("tool_call_id", "tc-none"), **extra}
    return request(server, "POST", f"/api/runs/{run_id}/approval", body)


def test_sse_streams_events_in_real_time(server):
    """同一条连接先重放历史，再实时推送；运行未结束就能看到工具输出。"""
    run_id = create_run(server)
    client = SSEClient(server, run_id)
    try:
        wait_until(lambda: any(e["type"] == "tool_call_end" for e in client.events))
        assert server.store.snapshot(run_id)["status"] in ("running", "waiting_approval")
        wait_until(lambda: any(e["type"] == "approval_requested" for e in client.events))
        before = len(client.events)
        status, _, _ = resolve(server, run_id)
        assert status == 200
        wait_until(
            lambda: any(e["type"] == "tool_call_delta" and e.get("tool_call_id") == "tc-3" for e in client.events[before:])
        )
        ids = [e["id"] for e in client.events]
        assert ids == sorted(ids) and len(set(ids)) == len(ids)
    finally:
        client.close()


def test_fresh_connection_replays_full_log(server):
    """模拟刷新：新连接不带 Last-Event-ID，收到完整事件日志并得到与服务端一致的界面状态。"""
    run_id = create_run(server)
    wait_until(lambda: server.store.snapshot(run_id)["status"] == "waiting_approval")
    client = SSEClient(server, run_id)
    try:
        wait_until(lambda: any(e["type"] == "approval_requested" for e in client.events))
        events = list(client.events)
        assert [e["id"] for e in events] == list(range(1, len(events) + 1))
        assert events[0]["type"] == "run_started"
        replayed = RunState(run_id=run_id)
        for event in events:
            replayed.apply(event)
        _, _, snapshot = request(server, "GET", f"/api/runs/{run_id}")
        assert replayed.snapshot() == {k: v for k, v in snapshot.items() if k not in ("worker_alive", "event_count")}
        assert replayed.snapshot()["pending_approval"]["name"] == "run_python"
    finally:
        client.close()

    tail = SSEClient(server, run_id, last_event_id=3)
    try:
        wait_until(lambda: len(tail.events) >= len(events) - 3)
        assert [e["id"] for e in tail.events] == list(range(4, len(events) + 1))
    finally:
        tail.close()

    # 刷新之后审批按钮仍然可用
    status, _, _ = resolve(server, run_id)
    assert status == 200


def test_cancel_endpoint_stops_worker(server):
    run_id = create_run(server)
    wait_until(lambda: any(c["status"] == "success" for c in server.store.snapshot(run_id)["tool_calls"]))
    status, _, body = request(server, "POST", "/api/runs", {"task": "另一个任务"})
    assert (status, body["error"]) == (409, f"运行 {run_id} 尚未结束，请先取消或等待完成。")
    status, _, _ = resolve(server, run_id)
    assert status == 409

    status, _, _ = request(server, "POST", f"/api/runs/{run_id}/cancel")
    assert status == 200
    worker = server.store.record(run_id).worker
    worker.join(3)
    snapshot = server.store.snapshot(run_id)
    assert snapshot["status"] == "cancelled"
    assert snapshot["worker_alive"] is False
    status, _, _ = request(server, "POST", f"/api/runs/{run_id}/cancel")
    assert status == 409


def test_artifact_download_after_completion(server):
    run_id = create_run(server)
    wait_until(lambda: server.store.snapshot(run_id)["status"] == "waiting_approval")
    assert download(server, f"/api/runs/{run_id}/artifacts/report.md")[0] == 404
    while server.store.snapshot(run_id)["status"] == "waiting_approval":
        resolve(server, run_id)
        time.sleep(0.05)
    wait_until(lambda: server.store.snapshot(run_id)["status"] == "completed")

    status, headers, body = download(server, f"/api/runs/{run_id}/artifacts/report.md")
    assert status == 200
    assert headers["Content-Type"].startswith("text/markdown")
    assert "attachment" in headers["Content-Disposition"] and "report.md" in headers["Content-Disposition"]
    assert body.decode("utf-8").startswith("# 活动复盘报告")

    status, headers, body = download(server, f"/api/runs/{run_id}/artifacts/stats.json")
    assert status == 200
    assert json.loads(body) == {
        "total": 8,
        "checked_in": 5,
        "attendance_rate": 62.5,
        "channels": {"公众号": 3, "朋友圈": 3, "朋友推荐": 2},
    }
    assert download(server, f"/api/runs/{run_id}/artifacts/missing.md")[0] == 404


def test_bad_requests(server):
    assert request(server, "POST", "/api/runs", {})[0] == 400
    assert request(server, "POST", "/api/runs", ["not", "object"])[0] == 400
    assert request(server, "GET", "/api/runs/zzz")[0] == 404
    assert request(server, "GET", "/nope")[0] == 404
    run_id = create_run(server)
    assert resolve(server, run_id, "maybe")[0] == 400
    wait_until(lambda: server.store.snapshot(run_id)["status"] == "waiting_approval")
    assert resolve(server, run_id, "approve", args="path")[0] == 400
    request(server, "POST", f"/api/runs/{run_id}/cancel")


def test_static_pages(server):
    status, headers, body = download(server, "/")
    assert status == 200 and headers["Content-Type"].startswith("text/html") and b"Tool Timeline" in body
    assert download(server, "/app.js")[0] == 200
    assert download(server, "/app.css")[0] == 200
    assert request(server, "GET", "/api/runs/current")[2] == {"run_id": None, "status": None}
