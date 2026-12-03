"""在本机浏览器中演示会话交接与人工审批，表单由服务端渲染。"""

from __future__ import annotations

import json
import secrets
from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from .cases import DEMOS
from .workflow import Capstone, WorkflowError

PAGE_HEAD = """<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>双 Agent 协作台</title>
<style>
  :root { color-scheme: light; font: 16px/1.6 system-ui, sans-serif; color: #172921; background: #f5f5ee; }
  * { box-sizing: border-box; }
  body { max-width: 1180px; margin: auto; padding: clamp(1rem, 4vw, 3rem); }
  header { border-bottom: 2px solid #244b39; margin-bottom: 1.6rem; padding-bottom: 1rem; }
  h1, h2, p { margin: 0 0 .8rem; }
  h1 { font-size: clamp(1.9rem, 5vw, 3.25rem); line-height: 1.18; letter-spacing: -.035em; }
  h2 { font-size: 1.2rem; }
  section, aside { background: #fff; border: 1px solid #d1d9cd; border-radius: .55rem; padding: 1.2rem; margin-bottom: 1rem; min-width: 0; }
  .layout { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 1fr); gap: 1rem; align-items: start; }
  .status { color: #31513f; font-weight: 650; margin-bottom: 0; }
  .approval { border-top: .32rem solid #ab6316; }
  .error { border-color: #a23a2e; color: #88271e; }
  .actions { display: flex; flex-wrap: wrap; gap: .6rem; margin-top: .9rem; }
  input, select, button { border-radius: .3rem; min-height: 2.75rem; font: inherit; }
  input, select { display: block; width: 100%; padding: .4rem .65rem; border: 1px solid #687d70; background: #fff; color: inherit; }
  label, dt { display: block; font-weight: 650; }
  button { background: #24553f; color: #fff; border: 1px solid #24553f; padding: .4rem 1rem; cursor: pointer; font-weight: 650; }
  .secondary { color: #24553f; background: #fff; }
  :focus-visible { outline: 3px solid #9c580d; outline-offset: 2px; }
  dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: .65rem 1rem; }
  dd { margin: 0; overflow-wrap: anywhere; }
  pre { max-height: 24rem; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; background: #edf2eb;
        border-radius: .3rem; padding: .75rem; line-height: 1.5; margin: 0; font-size: .87rem; }
  ol { padding-left: 1.45rem; margin-bottom: 0; }
  li + li { margin-top: .65rem; }
  li, .artifact { overflow-wrap: anywhere; }
  @media (max-width: 700px) { .layout { display: block; } }
  @media (max-width: 400px) { dl { display: block; } dd { margin-bottom: .55rem; } }
</style>
"""

STATUS_LABEL = {
    "researching": "研究中",
    "pending_approval": "等待审批",
    "approved": "已批准",
    "rejected": "已拒绝",
}
MODE_LABEL = {"agent_as_tool": "Agent-as-Tool", "handoff": "Handoff"}


def _render(app: Capstone, csrf: str, error: str = "") -> bytes:
    """根据当前会话显示有效的操作，并转义来自任务或外部研究服务的数据。"""
    session = app.session
    token = f'<input type="hidden" name="csrf" value="{escape(csrf)}">'
    parts = [PAGE_HEAD, '<body><header><h1>双 Agent 协作台</h1></header><main>']
    if error:
        parts.append(f'<section class="error" role="alert">{escape(error)}</section>')
    if session is None or session.status in {"approved", "rejected"}:
        options = "".join(
            f'<option value="{escape(task_id)}">{MODE_LABEL[task["mode"]]} · {escape(task["goal"])}</option>'
            for task_id, task in DEMOS.items()
        )
        parts.append(f"""<section aria-labelledby="start-title"><h2 id="start-title">选择实战任务</h2>
<form method="post" action="/">{token}
  <label for="task">任务目标</label><select id="task" name="task_id">{options}</select>
  <div class="actions"><button name="action" value="start">开始任务</button></div>
</form></section>""")
    if session is None:
        return ("".join(parts) + "</main></body></html>").encode()

    status = STATUS_LABEL.get(session.status, session.status)
    parts.append(f"""<section aria-labelledby="current-title"><h2 id="current-title">当前任务</h2>
<p>{escape(session.goal)}</p><p class="status">{MODE_LABEL[session.mode]} · 当前接待 {escape(session.owner)} · {escape(status)}</p>
</section><div class="layout"><div>""")
    if session.status == "researching":
        parts.append(f"""<section aria-labelledby="handoff-title"><h2 id="handoff-title">继续研究</h2>
<form method="post" action="/">{token}
  <label for="question">向 Research Agent 追问</label>
  <input id="question" name="question" maxlength="500" required>
  <div class="actions"><button name="action" value="follow_up">发送追问</button></div>
</form><form method="post" action="/">{token}
  <div class="actions"><button class="secondary" name="action" value="return">交还给 Coordinator Agent</button></div>
</form></section>""")
    approval = session.approval
    if approval is not None:
        parameters = escape(json.dumps(approval.parameters, ensure_ascii=False, indent=2))
        parts.append(f"""<section class="approval" aria-labelledby="approval-title">
<h2 id="approval-title">人工审批</h2>
<dl><dt>动作</dt><dd>{escape(approval.action)}</dd>
    <dt>对象</dt><dd>{escape(approval.target)}</dd>
    <dt>参数</dt><dd><pre tabindex="0">{parameters}</pre></dd>
    <dt>影响</dt><dd>{escape(approval.impact)}</dd>
    <dt>是否可撤销</dt><dd>{'是' if approval.reversible else '否'}</dd></dl>""")
        if session.status == "pending_approval":
            parts.append(f"""<form method="post" action="/">{token}
<input type="hidden" name="approval_id" value="{escape(approval.id)}">
<div class="actions"><button name="action" value="approve">批准并写入</button>
<button class="secondary" name="action" value="reject">拒绝写入</button></div></form>""")
        parts.append("</section>")
    if session.artifact is not None:
        parts.append(f'<section><h2>已生成产物</h2><code class="artifact">{escape(session.artifact)}</code></section>')
    if session.plan is not None:
        parts.append(f'<section><h2>最终方案</h2><pre tabindex="0">{escape(session.plan)}</pre></section>')
    if session.report is not None:
        report = escape(json.dumps(session.report, ensure_ascii=False, indent=2))
        parts.append(f'<section><h2>研究交付</h2><pre tabindex="0">{report}</pre></section>')
    events = "".join(
        f'<li><strong>{escape(event["actor"])} · {escape(event["action"])}</strong><br>{escape(str(event["detail"]))}</li>'
        for event in session.events
    )
    parts.append(f'</div><aside><h2>协作轨迹</h2><ol>{events}</ol></aside></div></main></body></html>')
    return "".join(parts).encode()


class _ApprovalHandler(BaseHTTPRequestHandler):
    """处理本机表单请求，写操作由工作流按审批编号执行。"""

    server: ApprovalServer
    timeout = 5

    def _check_request(self) -> bool:
        # 校验 Host 防止 DNS 重绑定；表单另用随机令牌阻止跨站提交。
        if self.headers.get_all("Host") != [self.server.host]:
            self.send_error(HTTPStatus.FORBIDDEN)
            return False
        if self.path != "/":
            self.send_error(HTTPStatus.NOT_FOUND)
            return False
        return True

    def _page(self, status: HTTPStatus = HTTPStatus.OK, error: str = "") -> None:
        body = _render(self.server.app, self.server.csrf, error)
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self._check_request():
            self._page()

    def do_POST(self) -> None:
        if not self._check_request():
            return
        origin = self.headers.get_all("Origin")
        if origin is not None and origin != [f"http://{self.server.host}"]:
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if self.headers.get_content_type() != "application/x-www-form-urlencoded":
            self.send_error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
            return
        try:
            lengths = self.headers.get_all("Content-Length", [])
            if len(lengths) != 1 or self.headers.get("Transfer-Encoding"):
                raise ValueError
            length = int(lengths[0])
            if not 0 < length <= 8192:
                raise ValueError
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError
            fields = parse_qs(raw.decode(), keep_blank_values=True, errors="strict", max_num_fields=4)
            if any(len(values) != 1 for values in fields.values()):
                raise ValueError
        except (ValueError, TimeoutError):
            self.send_error(HTTPStatus.BAD_REQUEST)
            return
        form = {key: values[0] for key, values in fields.items()}
        if not secrets.compare_digest(form.pop("csrf", "").encode(), self.server.csrf.encode()):
            self.send_error(HTTPStatus.FORBIDDEN)
            return

        try:
            app = self.server.app
            action = form.pop("action", "")
            if action == "start" and form.keys() == {"task_id"}:
                app.start(form["task_id"])
            elif action == "follow_up" and form.keys() == {"question"} and len(form["question"]) <= 500:
                app.follow_up(form["question"])
            elif action == "return" and not form:
                app.return_to_coordinator()
            elif action in {"approve", "reject"} and form.keys() == {"approval_id"}:
                app.decide(form["approval_id"], action)
            else:
                self._page(HTTPStatus.BAD_REQUEST, "表单参数无效。")
                return
        except WorkflowError as exc:
            self._page(HTTPStatus.CONFLICT, str(exc))
            return
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", "/")
        self.end_headers()


class ApprovalServer(HTTPServer):
    """请求串行处理，同一会话的审批和重复提交不会并发执行。"""

    def __init__(self, workspace: Path, port: int) -> None:
        self.app = Capstone(workspace)
        self.csrf = secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1", port), _ApprovalHandler)
        self.host = f"127.0.0.1:{self.server_port}"


def serve(workspace: Path, port: int) -> None:
    """启动仅监听 127.0.0.1 的审批界面，直到收到退出信号。"""
    with ApprovalServer(workspace, port) as server:
        print(f"打开 http://{server.host}，产物目录 {workspace.resolve()}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
