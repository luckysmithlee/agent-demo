"""用内存流验证 HTTP 解析、音频审批和本机访问边界。"""

import json
from io import BytesIO
from types import SimpleNamespace
from urllib.parse import quote

import pytest

from association_voice_qa.server import _Handler, create_server
from association_voice_qa.session import SessionStore

HOST = "127.0.0.1:8000"


def _request(store, path, body=b"{}", *, method="POST", **headers):
    request_headers = {
        "Host": HOST,
        "Content-Length": str(len(body)),
        "Content-Type": "application/json",
    } | headers
    head = [f"{method} {path} HTTP/1.1", *(f"{name}: {value}" for name, value in request_headers.items())]
    input_stream = BytesIO("\r\n".join([*head, "", ""]).encode("ascii") + body)
    output_stream = BytesIO()
    socket = SimpleNamespace(settimeout=lambda _: None, makefile=lambda *_: input_stream, sendall=output_stream.write)
    _Handler(socket, ("127.0.0.1", 12345), SimpleNamespace(allowed_hosts={HOST}, sessions=store))
    response_head, response_body = output_stream.getvalue().split(b"\r\n\r\n", 1)
    return int(response_head.split()[1]), response_head, response_body


def test_audio_reject_and_cross_origin_approval():
    store = SessionStore()
    status, _, response = _request(store, "/api/sessions")
    assert status == 201
    session_id = json.loads(response)["id"]
    session_url = f"/api/sessions/{session_id}"

    status, _, response = _request(store, session_url + "/turns", b"test audio", **{
        "Content-Type": "application/octet-stream",
        "X-Audio-Name": quote("场地问答.wav"),
    })
    assert status == 201
    turn = json.loads(response)["turns"][0]
    turn_url = f"{session_url}/turns/{turn['id']}"
    assert turn["status"] == "pending_approval"
    assert turn["approval"]["filename"] == "场地问答.wav"

    status, _, _ = _request(store, turn_url + "/approve", Origin="https://external.example")
    assert status == 403
    status, _, response = _request(store, session_url, method="GET")
    assert status == 200 and json.loads(response)["turns"][0]["status"] == "pending_approval"

    status, _, response = _request(store, turn_url + "/reject", Origin=f"http://{HOST}")
    assert status == 200 and json.loads(response)["turns"][0]["status"] == "rejected"


def test_rejects_non_local_host_and_bad_request_bodies():
    store = SessionStore()
    assert _request(store, "/api/sessions", Host="external.example:8000")[0] == 403
    assert _request(store, "/api/sessions", **{"Content-Type": "text/plain"})[0] == 415
    assert _request(store, "/api/sessions", b"[]")[0] == 400
    assert _request(store, "/api/sessions", **{"Content-Length": "-1"})[0] == 400
    assert _request(store, "/api/sessions", **{"Content-Length": "9000"})[0] == 413
    assert _request(store, "/api/sessions", b"{", **{"Content-Length": "2"})[0] == 400
    with pytest.raises(ValueError, match="回环地址"):
        create_server(host="0.0.0.0")


def test_static_html_sets_local_content_policy():
    status, headers, body = _request(SessionStore(), "/", method="GET")
    assert status == 200 and b"text/html" in headers
    assert b"script-src 'self'" in headers and b"frame-ancestors 'none'" in headers
    assert b"<html" in body
