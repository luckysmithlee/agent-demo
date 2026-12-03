"""提供本机审批界面和会话接口，浏览器只从当前来源提交审批决定。"""

from __future__ import annotations

import json
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

from .session import SessionError, SessionStore

_STATIC_DIR = Path(__file__).with_name("static")
_STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
_LOCAL_HOSTS = ("127.0.0.1", "localhost")
_MAX_JSON_BYTES = 8192
_MAX_AUDIO_BYTES = 25_000_000
_ID = r"([a-zA-Z0-9_-]{1,64})"
_SESSIONS = "/api/sessions"
_SESSION = re.compile(rf"{_SESSIONS}/{_ID}")
_TURNS = re.compile(rf"{_SESSIONS}/{_ID}/turns")
_DECISION = re.compile(rf"{_SESSIONS}/{_ID}/turns/{_ID}/(approve|reject|cancel)")


class _RequestError(ValueError):
    """携带 HTTP 状态的输入错误，响应不会回显请求体。"""

    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status


class _Handler(BaseHTTPRequestHandler):
    """校验来源、大小和数据形状，再交给同一会话存储。"""

    server: _Server
    timeout = 10

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch()

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch()

    def _dispatch(self) -> None:
        try:
            self._check_origin()
            path = self.path.partition("?")[0]
            if self.command == "GET":
                self._get(path)
            else:
                self._post(path)
        except (_RequestError, SessionError) as error:
            self._send_json({"error": str(error)}, error.status)
        except TimeoutError:
            self._send_json({"error": "接收请求超时，请检查连接后重试。"}, HTTPStatus.REQUEST_TIMEOUT)
        except (BrokenPipeError, ConnectionResetError):
            return

    def _check_origin(self) -> None:
        # Host 拒绝 DNS 重绑定；跨站表单发不出接口所需的媒体类型。
        hosts = self.headers.get_all("Host", [])
        origins = self.headers.get_all("Origin", [])
        if len(hosts) != 1 or hosts[0].lower() not in self.server.allowed_hosts:
            raise _RequestError(HTTPStatus.FORBIDDEN, "审批界面只接受本机地址。")
        if origins and origins != [f"http://{hosts[0].lower()}"]:
            raise _RequestError(HTTPStatus.FORBIDDEN, "请求来源与本机审批界面不一致。")

    def _get(self, path: str) -> None:
        if path in _STATIC:
            name, content_type = _STATIC[path]
            self._send((_STATIC_DIR / name).read_bytes(), content_type)
            return
        session = _SESSION.fullmatch(path)
        if session:
            self._send_json(self.server.sessions.snapshot(session[1]))
            return
        raise _RequestError(HTTPStatus.NOT_FOUND, "接口不存在。")

    def _post(self, path: str) -> None:
        store = self.server.sessions
        if path == _SESSIONS:
            self._read_empty_object()
            self._send_json(store.create(), HTTPStatus.CREATED)
            return
        turns = _TURNS.fullmatch(path)
        if turns:
            self._send_json(self._start_turn(turns[1]), HTTPStatus.CREATED)
            return
        decision = _DECISION.fullmatch(path)
        if decision:
            self._read_empty_object()
            self._send_json(store.decide(*decision.groups()))
            return
        raise _RequestError(HTTPStatus.NOT_FOUND, "接口不存在。")

    def _start_turn(self, session_id: str) -> dict:
        media = self.headers.get_content_type()
        store = self.server.sessions
        if media == "application/json":
            body = self._read_json()
            if body.keys() != {"text"} or not isinstance(body["text"], str):
                raise _RequestError(HTTPStatus.BAD_REQUEST, "请输入文本问题。")
            try:
                body["text"].encode("utf-8")
            except UnicodeError as error:
                raise _RequestError(HTTPStatus.BAD_REQUEST, "问题包含无效字符。") from error
            return store.start_text(session_id, body["text"])
        if media == "application/octet-stream":
            names = self.headers.get_all("X-Audio-Name", [])
            if len(names) != 1 or len(names[0]) > 1024 or not names[0].isascii():
                raise _RequestError(HTTPStatus.BAD_REQUEST, "缺少有效的录音文件名。")
            try:
                filename = unquote(names[0], errors="strict")
            except UnicodeError as error:
                raise _RequestError(HTTPStatus.BAD_REQUEST, "录音文件名编码无效。") from error
            if not filename.strip() or any(char in filename for char in "/\\") or not filename.isprintable():
                raise _RequestError(HTTPStatus.BAD_REQUEST, "录音文件名无效。")
            return store.start_audio(session_id, filename, self._read_body(_MAX_AUDIO_BYTES))
        raise _RequestError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "请选择文本问题或录音文件。")

    def _read_empty_object(self) -> None:
        if self._read_json():
            raise _RequestError(HTTPStatus.BAD_REQUEST, "该接口不接收额外参数。")

    def _read_json(self) -> dict:
        if self.headers.get_content_type() != "application/json":
            raise _RequestError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "请求须使用 JSON 格式。")
        raw = self._read_body(_MAX_JSON_BYTES)
        try:
            value = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError) as error:
            raise _RequestError(HTTPStatus.BAD_REQUEST, "JSON 请求格式无效。") from error
        if not isinstance(value, dict):
            raise _RequestError(HTTPStatus.BAD_REQUEST, "请求体须为 JSON 对象。")
        return value

    def _read_body(self, limit: int) -> bytes:
        lengths = self.headers.get_all("Content-Length", [])
        if (
            self.headers.get_all("Transfer-Encoding") or len(lengths) != 1
            or not re.fullmatch(r"[0-9]{1,10}", lengths[0])
        ):
            raise _RequestError(HTTPStatus.BAD_REQUEST, "请求长度无效。")
        size = int(lengths[0])
        if size > limit:
            raise _RequestError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "请求体超出大小上限。")
        if not size:
            raise _RequestError(HTTPStatus.BAD_REQUEST, "请求体不能为空。")
        raw = self.rfile.read(size)
        if len(raw) != size:
            raise _RequestError(HTTPStatus.BAD_REQUEST, "请求未完整接收，请检查连接后重试。")
        return raw

    def _send_json(self, value: dict, status: int = HTTPStatus.OK) -> None:
        self._send(json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", status)

    def _send(self, data: bytes, content_type: str, status: int = HTTPStatus.OK) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                "img-src 'self' data:; media-src 'self' blob:; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
            )
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            return

    def log_message(self, format: str, *args) -> None:
        # 会话编号出现在路径中，运行日志不记录请求路径和录音名称。
        return


class _Server(ThreadingHTTPServer):
    """让轮询和打断请求独立处理，共享同一个会话存储。"""

    def __init__(self, host: str, port: int, sessions: SessionStore) -> None:
        super().__init__((host, port), _Handler)
        self.sessions = sessions
        self.allowed_hosts = {f"{name}:{self.server_port}" for name in _LOCAL_HOSTS}
        if self.server_port == 80:
            self.allowed_hosts.update(_LOCAL_HOSTS)


def create_server(host: str = "127.0.0.1", port: int = 8000, *, sessions: SessionStore | None = None) -> _Server:
    """创建仅监听回环地址的 HTTP 服务。传入端口 0 可由系统选取空闲端口。"""
    if host not in _LOCAL_HOSTS:
        raise ValueError("审批界面仅允许绑定本机回环地址。")
    return _Server(host, port, sessions if sessions is not None else SessionStore())


def serve(port: int) -> None:
    """运行审批界面，按 Ctrl+C 退出。"""
    with create_server(port=port) as server:
        print(f"打开 http://127.0.0.1:{server.server_port} 使用审批界面。", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
