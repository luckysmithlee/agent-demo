"""通过真实 HTTP 报文验证审批与会话交接的浏览器入口。"""

import json
import re
import socket
from html import escape
from http.client import HTTPResponse
from threading import Thread
from types import SimpleNamespace
from urllib.parse import urlencode

from two_agent_capstone.web import _ApprovalHandler
from two_agent_capstone.workflow import Capstone


def _request(server, fields=None, *, host=None, origin=None):
    """用已连接的本地套接字驱动 HTTP 处理器，避免测试依赖 TCP 端口。"""
    headers = [f"Host: {host or server.host}"]
    body = b""
    method = "GET"
    if fields is not None:
        method = "POST"
        body = urlencode(fields).encode()
        headers.extend(["Content-Type: application/x-www-form-urlencoded", f"Content-Length: {len(body)}"])
    if origin is not None:
        headers.append(f"Origin: {origin}")
    request = "\r\n".join([f"{method} / HTTP/1.1", *headers, "", ""]).encode() + body
    client, handler = socket.socketpair()

    def respond():
        with handler:
            _ApprovalHandler(handler, ("127.0.0.1", 0), server)

    Thread(target=respond, daemon=True).start()
    with client:
        client.settimeout(5)
        client.sendall(request)
        with HTTPResponse(client) as response:
            response.begin()
            return response.status, response.read().decode()


def test_browser_approval_and_handoff(tmp_path):
    server = SimpleNamespace(app=Capstone(tmp_path), csrf="test-session-token", host="127.0.0.1:8765")
    status, page = _request(server)
    assert status == 200
    assert "Agent-as-Tool" in page and "Handoff" in page
    csrf = re.search(r'name="csrf" value="([^"]+)"', page)[1]
    assert _request(server, host="example.org")[0] == 403
    assert _request(server, {"action": "start", "task_id": "git-workshop"})[0] == 403
    start = {"csrf": csrf, "action": "start", "task_id": "git-workshop"}
    assert _request(server, start, host="example.org")[0] == 403
    assert _request(server, start, origin="https://example.org")[0] == 403
    assert server.app.session is None

    assert _request(server, start, origin=f"http://{server.host}")[0] == 303
    status, page = _request(server)
    assert status == 200
    assert all(f"<dt>{label}</dt>" in page for label in ("动作", "对象", "参数", "影响", "是否可撤销"))
    approval = server.app.session.approval
    assert escape(json.dumps(approval.parameters, ensure_ascii=False, indent=2)) in page
    assert list(tmp_path.iterdir()) == []
    approve = {"csrf": csrf, "action": "approve", "approval_id": approval.id}
    assert _request(server, approve)[0] == 303
    assert _request(server, approve)[0] == 409
    output = tmp_path / approval.parameters["path"]
    assert output.read_text(encoding="utf-8") == approval.parameters["content"]
    assert "已生成产物" in _request(server)[1]

    assert _request(server, {**start, "task_id": "python-repro"})[0] == 303
    _, page = _request(server)
    assert "当前接待 Research Agent" in page
    assert "向 Research Agent 追问" in page and "交还给 Coordinator Agent" in page
    assert "人工审批" not in page
    question = "<验证>CI 如何发现锁文件过期？"
    assert _request(server, {"csrf": csrf, "action": "follow_up", "question": question})[0] == 303
    _, page = _request(server)
    assert question not in page and escape(question) in page
    assert _request(server, {"csrf": csrf, "action": "return"})[0] == 303
    _, page = _request(server)
    assert "等待审批" in page and "向 Research Agent 追问" not in page
    assert "当前接待 Coordinator Agent" in page
    approval = server.app.session.approval
    assert _request(server, {"csrf": csrf, "action": "reject", "approval_id": approval.id})[0] == 303
    assert "已拒绝" in _request(server)[1]
    assert list(tmp_path.iterdir()) == [output]
