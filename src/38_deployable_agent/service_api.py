"""HTTP 控制面只负责鉴权、提交任务、读取状态和处理人工决定。"""

import asyncio
import json
import os
import re
import sqlite3
from hmac import compare_digest
from typing import Literal, TypeVar

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from service_store import Conflict, NotFound, Store
from service_worker import valid_report_path

MAX_BODY_BYTES = 16_384
TERMINAL = {"COMPLETED", "FAILED", "CANCELED"}
IDEMPOTENCY_KEY = re.compile(r"[a-zA-Z0-9._:-]{1,128}")
Body = TypeVar("Body", bound=BaseModel)


class RunRequest(BaseModel):
    """客户端只能声明任务、业务动作及报告名。"""

    model_config = ConfigDict(extra="forbid", strict=True)
    task: str = Field(min_length=1, max_length=2000)
    operation: Literal["answer", "write_report"] = "answer"
    path: str | None = Field(default=None, max_length=100)


class ApprovalRequest(BaseModel):
    """审核人只能批准或拒绝此前冻结的动作。"""

    model_config = ConfigDict(extra="forbid", strict=True)
    decision: Literal["approved", "rejected"]


async def read_body(request: Request, schema: type[Body]) -> Body:
    """在解析前限制实际接收的字节数，也适用于分块上传。"""
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise HTTPException(415, "请提交 application/json。")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY_BYTES:
            raise HTTPException(413, "请求体过大。")
        body.extend(chunk)
    try:
        return schema.model_validate_json(body)
    except ValidationError:
        # 校验错误的默认表示可能包含原始输入，API 只返回固定错误文案。
        raise HTTPException(422, "请求字段不合法。") from None


def usage(events: list[dict]) -> dict:
    """累计已持久化的调用与计量，包含重试前已产生的记录。"""
    model_calls = [event for event in events if event["event"] == "model_call"]
    total = {key: sum(event.get(key, 0) for event in model_calls) for key in (
        "input_tokens", "output_tokens", "cached_tokens", "estimated_cost_usd",
    )}
    return total | {
        "model_calls": len(model_calls), "tool_calls": sum(event["event"] == "tool_started" for event in events),
        "usage_kind": "fixture_estimate",
    }


def create_app(
    *, store: Store | None = None, user_token: str | None = None, approver_token: str | None = None,
) -> FastAPI:
    """由部署环境提供两种凭证，测试可注入隔离的数据库和凭证。"""
    if user_token is None or approver_token is None:
        user_token = os.environ.get("AGENT_USER_TOKEN", "")
        approver_token = os.environ.get("AGENT_APPROVER_TOKEN", "")
        if min(len(user_token), len(approver_token)) < 32:
            raise ValueError("环境中的两种令牌至少各需 32 个字符。")
    if not user_token or not approver_token or user_token == approver_token:
        raise ValueError("需配置两个不同的 AGENT_USER_TOKEN 和 AGENT_APPROVER_TOKEN。")
    user_secret, approver_secret = user_token.encode(), approver_token.encode()
    store = store if store is not None else Store(os.environ.get("AGENT_DB", "./state.sqlite3"))
    app = FastAPI(title="协会助手服务", docs_url=None, redoc_url=None, openapi_url=None)

    def authorize(request: Request, scope: Literal["read", "submit", "approve"]) -> None:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise HTTPException(401, "需要 Bearer 凭证。", headers={"WWW-Authenticate": "Bearer"})
        value = token.encode()
        user = compare_digest(value, user_secret)
        approver = compare_digest(value, approver_secret)
        if not (user or approver):
            raise HTTPException(401, "Bearer 凭证无效。", headers={"WWW-Authenticate": "Bearer"})
        if (scope == "approve" and not approver) or (scope == "submit" and not user):
            raise HTTPException(403, "当前角色没有此权限。")

    @app.exception_handler(NotFound)
    async def not_found(_: Request, exc: NotFound) -> JSONResponse:
        return JSONResponse({"detail": "运行或审批不存在。"}, status_code=404)

    @app.exception_handler(Conflict)
    async def conflict(_: Request, exc: Conflict) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(sqlite3.OperationalError)
    async def database_unavailable(_: Request, exc: sqlite3.OperationalError) -> JSONResponse:
        return JSONResponse({"detail": "状态库暂不可用。"}, status_code=503, headers={"Retry-After": "1"})

    @app.get("/healthz")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/readyz")
    def ready() -> dict:
        store.ping()
        return {"status": "ready"}

    @app.post("/runs", status_code=202)
    async def submit(request: Request, response: Response) -> dict:
        authorize(request, "submit")
        payload = await read_body(request, RunRequest)
        task = payload.model_dump()
        task["task"] = task["task"].strip()
        if not task["task"]:
            raise HTTPException(422, "任务不能为空。")
        if task["operation"] == "write_report" and not valid_report_path(task["path"]):
            raise HTTPException(422, "报告名必须是合法的 Markdown 文件名。")
        if task["operation"] == "answer" and task["path"] is not None:
            raise HTTPException(422, "问答任务不能指定报告名。")
        key = request.headers.get("idempotency-key")
        if key is not None and not IDEMPOTENCY_KEY.fullmatch(key):
            raise HTTPException(422, "Idempotency-Key 格式不合法。")
        run = await asyncio.to_thread(store.create, task, key=key)
        response.headers["Location"] = f"/runs/{run['id']}"
        return {"run_id": run["id"]}

    @app.get("/runs/{run_id}")
    def get_run(run_id: str, request: Request, response: Response) -> dict:
        authorize(request, "read")
        run = store.get(run_id)
        response.headers["Cache-Control"] = "no-store"
        return run | {"usage": usage(store.events(run_id))}

    @app.get("/runs/{run_id}/events", response_class=StreamingResponse)
    async def get_events(run_id: str, request: Request, follow: bool = False) -> StreamingResponse:
        authorize(request, "read")
        cursor = request.headers.get("last-event-id", "0")
        if not re.fullmatch(r"[0-9]{1,19}", cursor) or int(cursor) >= 2**63:
            raise HTTPException(422, "Last-Event-ID 必须是非负整数。")
        after = int(cursor)
        current = await asyncio.to_thread(store.get, run_id)
        initial = await asyncio.to_thread(store.events, run_id, after)

        async def feed():
            next_id, status, events = after, current["status"], initial
            loop = asyncio.get_running_loop()
            heartbeat = loop.time() + 10
            while True:
                for row in events:
                    next_id = row["seq"]
                    yield f"id: {next_id}\nevent: {row['event']}\ndata: {json.dumps(row, ensure_ascii=False)}\n\n"
                if not follow or status in TERMINAL:
                    return
                if loop.time() >= heartbeat:
                    yield ": heartbeat\n\n"
                    heartbeat = loop.time() + 10
                await asyncio.sleep(0.2)
                try:
                    status = (await asyncio.to_thread(store.get, run_id))["status"]
                    events = await asyncio.to_thread(store.events, run_id, next_id)
                except sqlite3.OperationalError:
                    yield 'event: stream_error\nretry: 1000\ndata: {"code":"database_unavailable"}\n\n'
                    return

        return StreamingResponse(
            feed(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @app.post("/runs/{run_id}/cancel")
    def cancel(run_id: str, request: Request) -> dict:
        authorize(request, "submit")
        return store.cancel(run_id)

    @app.post("/runs/{run_id}/approvals/{approval_id}")
    async def approval(run_id: str, approval_id: str, request: Request) -> dict:
        authorize(request, "approve")
        payload = await read_body(request, ApprovalRequest)
        return await asyncio.to_thread(store.decide, run_id, approval_id, payload.decision)

    return app
