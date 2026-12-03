"""标准库 HTTP 服务：静态页面、运行控制接口和 SSE 事件流。

SSE 连接先补发历史事件，再持续推送新事件。浏览器刷新页面会建立新连接并从头
重放；EventSource 自动重连时带上 Last-Event-ID，只补发缺失的部分。
"""

from __future__ import annotations

import json
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .store import NoPendingApprovalError, NotCancellableError, RunActiveError, RunNotFound, RunStore

STATIC_TYPES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
}
MAX_BODY_BYTES = 1 << 20
SSE_PING_SECONDS = 15.0
RUN_ID = r"([0-9a-f]{6,32})"


class Handler(BaseHTTPRequestHandler):
    server: PanelServer

    GET_ROUTES = (
        (r"^/(app\.js|app\.css|index\.html)?$", "serve_static"),
        (r"^/favicon\.ico$", "serve_nothing"),
        (r"^/api/runs/current$", "serve_current"),
        (rf"^/api/runs/{RUN_ID}$", "serve_snapshot"),
        (rf"^/api/runs/{RUN_ID}/events$", "stream_events"),
        (rf"^/api/runs/{RUN_ID}/artifacts/([^/]+)$", "serve_artifact"),
    )
    POST_ROUTES = (
        (r"^/api/runs$", "create_run"),
        (rf"^/api/runs/{RUN_ID}/cancel$", "cancel_run"),
        (rf"^/api/runs/{RUN_ID}/approval$", "resolve_approval"),
    )

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch(self.GET_ROUTES)

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch(self.POST_ROUTES)

    def _dispatch(self, routes) -> None:
        path = urlsplit(self.path).path
        for pattern, name in routes:
            match = re.match(pattern, path)
            if match is None:
                continue
            try:
                getattr(self, name)(*match.groups())
            except RunNotFound as exc:
                self.send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
            except (RunActiveError, NoPendingApprovalError, NotCancellableError) as exc:
                self.send_json({"error": str(exc)}, HTTPStatus.CONFLICT)
            except (ValueError, json.JSONDecodeError) as exc:
                self.send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except (BrokenPipeError, ConnectionResetError):
                return  # 客户端已断开，没有响应对象可以写
            return
        self.send_json({"error": "接口不存在"}, HTTPStatus.NOT_FOUND)

    # ---- 响应工具 ----

    def send_json(self, payload, status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict:
        """读取 JSON 对象请求体；空请求体视为 {}。"""
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY_BYTES:
            raise ValueError("请求体过大。")
        raw = self.rfile.read(length) if length else b""
        data = json.loads(raw.decode("utf-8")) if raw else {}
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象。")
        return data

    # ---- 静态页面 ----

    def serve_static(self, *groups) -> None:
        path = "/" + (groups[0] or "")  # 访问 / 时可选分组不参与匹配，值为 None
        name, mime = STATIC_TYPES[path]
        data = (self.server.static_dir / name).read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")  # 改了 JS/CSS 后刷新页面即可看到
        self.end_headers()
        self.wfile.write(data)

    def serve_nothing(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()

    # ---- 运行读取 ----

    def serve_current(self) -> None:
        self.send_json(self.server.store.current())

    def serve_snapshot(self, run_id: str) -> None:
        self.send_json(self.server.store.snapshot(run_id))

    def stream_events(self, run_id: str) -> None:
        """SSE：先补发 last_id 之后的事件，再阻塞等待新事件。"""
        store = self.server.store
        store.snapshot(run_id)  # 运行不存在时在写响应头之前返回 404
        last_id = int(self.headers.get("Last-Event-ID") or 0)
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            while True:
                events = store.wait_for_events(run_id, last_id, SSE_PING_SECONDS)
                if not events:
                    self.wfile.write(b": ping\n\n")  # 注释行：防止空闲连接被中间设备断开
                for event in events:
                    line = f"id: {event['id']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
                    self.wfile.write(line.encode("utf-8"))
                self.wfile.flush()
                if events:
                    last_id = events[-1]["id"]
        except (BrokenPipeError, ConnectionResetError):
            return  # 客户端断开连接

    def serve_artifact(self, run_id: str, raw_name: str) -> None:
        artifact = self.server.store.get_artifact(run_id, unquote(raw_name))
        if artifact is None:
            raise RunNotFound("产物不存在。")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", artifact.mime)
        self.send_header("Content-Disposition", f'attachment; filename="{artifact.name}"')
        self.send_header("Content-Length", str(len(artifact.content)))
        self.end_headers()
        self.wfile.write(artifact.content)

    # ---- 运行控制 ----

    def create_run(self) -> None:
        task = self.read_json().get("task")
        record = self.server.store.create_run(task)
        self.send_json({"run_id": record.run_id}, HTTPStatus.CREATED)

    def cancel_run(self, run_id: str) -> None:
        self.server.store.cancel(run_id)
        self.send_json({"ok": True})

    def resolve_approval(self, run_id: str) -> None:
        """body: {"tool_call_id": "tc-3", "decision": "approve" | "reject", "args": {...可选}}"""
        body = self.read_json()
        tool_call_id = body.get("tool_call_id")
        if not isinstance(tool_call_id, str) or not tool_call_id.strip():
            raise ValueError("tool_call_id 必填，用于绑定本次审批对应的工具调用。")
        resolved = self.server.store.resolve_approval(
            run_id,
            body.get("decision", ""),
            body.get("args"),
            tool_call_id=tool_call_id,
        )
        self.send_json({"ok": True, "tool_call_id": resolved})

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        # 默认日志带时间和地址，这里只保留方法、路径和状态码
        print(f"[http] {args[0]} {args[1]} {args[2] if len(args) > 2 else ''}".rstrip(), flush=True)


class PanelServer(ThreadingHTTPServer):
    """每个请求一个线程；SSE 连接会长期占用线程，因此用守护线程避免阻塞进程退出。"""

    daemon_threads = True

    def __init__(self, address, store: RunStore) -> None:
        super().__init__(address, Handler)
        self.store = store
        self.static_dir = Path(__file__).resolve().parent / "static"
