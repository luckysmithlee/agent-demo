# 本册综合实战 · 把 Agent 做成可上线服务

把协会助手做成异步 HTTP 服务。提交任务立即拿到 `run_id`，Worker 从持久队列领取任务，复用 [Lab 07 的场地工具](../07_association_toolkit/README.md)和 [Lab 14 的知识库](../14_association_knowledge/README.md)，并读取 SQLite 中的语言偏好。问答可以直接完成，报告写入必须由独立凭证持有者审批。API、Worker、持久状态、Trace、安全与故障恢复一起参加上线验收。

```mermaid
flowchart LR
    User[请求方] --> API[HTTP API]
    Reviewer[审批人] --> API
    API <-->|提交、审批、取消和读取| DB[(SQLite 队列、状态、Trace、Memory、报告)]
    Worker <-->|租约领取与事务提交| DB
    Worker --> RAG[协会知识检索]
    Worker --> Tool[只读场地工具]
    Worker --> Gate[工具白名单与虚拟报告空间]
    API -->|SSE 与断线续读| User
```

## 本地运行

从仓库根目录进入本实战。两种令牌分开生成。下面在同一终端启动两个进程，方便继续执行验收命令。

```bash
cd src/38_deployable_agent
uv sync --locked --extra dev
export AGENT_DB="$(mktemp -d)/state.sqlite3"
export AGENT_USER_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
export AGENT_APPROVER_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
uv run --locked --no-sync python -m service_worker & worker_pid=$!
uv run --locked --no-sync uvicorn service_api:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log & api_pid=$!
trap 'kill "$api_pid" "$worker_pid" 2>/dev/null || true' EXIT
curl -fsS --retry 5 --retry-connrefused http://127.0.0.1:8000/readyz
```

| API | 角色 | 行为 |
| --- | --- | --- |
| `POST /runs` | 请求方 | 返回 `202` 和 `run_id`。携带 `Idempotency-Key` 时，相同请求重放原 ID，内容有变化返回 `409`。 |
| `GET /runs/{id}` | 请求方、审批人 | 读取状态、结果、审批预览、错误和计量汇总。 |
| `GET /runs/{id}/events` | 请求方、审批人 | 用 SSE 重放 Trace。`?follow=true` 持续接收直到终态，`Last-Event-ID` 从指定序号之后续读。 |
| `POST /runs/{id}/cancel` | 请求方 | 标记取消并撤销 Worker 提交权限。 |
| `POST /runs/{id}/approvals/{approval_id}` | 审批人 | 提交 `approved` 或 `rejected`，只作用于对应运行当前的审批。 |
| `GET /healthz`、`GET /readyz` | 探针 | 分别检查 API 活性和 SQLite 可读性。 |

## 验收一次成功和一次失败

先运行问答并沿同一个 `run_id` 看 Trace。将问题改成 `A201 场地多大？` 可观察场地工具的执行。

```bash
base=http://127.0.0.1:8000
run_id=$(curl -fsS "$base/runs" -H "Authorization: Bearer $AGENT_USER_TOKEN" \
  -H 'Content-Type: application/json' -H 'Idempotency-Key: demo-qa' \
  -d '{"task":"公开活动开始前多久停止线上报名？"}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["run_id"])')
curl -fsSN "$base/runs/$run_id/events?follow=true" -H "Authorization: Bearer $AGENT_USER_TOKEN"
curl -fsS "$base/runs/$run_id" -H "Authorization: Bearer $AGENT_USER_TOKEN"
```

再提交 `{"task":"公开活动开始前多久停止线上报名？","operation":"write_report","path":"report.md"}`。轮询新运行直到 `WAITING_APPROVAL`，从快照核对 `approval.id`、文件名和正文。把 `run_id` 和 `approval_id` 替换为这次运行的值，提交审批。

```bash
curl -fsS -X POST "$base/runs/$run_id/approvals/$approval_id" \
  -H "Authorization: Bearer $AGENT_APPROVER_TOKEN" -H 'Content-Type: application/json' \
  -d '{"decision":"approved"}'
```

刷新快照直到 `COMPLETED`，查看 `result.artifact`。另起一条报告任务，在待审批时用请求方凭证 `POST /runs/{id}/cancel`，随后尝试批准旧申请。Trace 应显示取消，对应运行没有 `artifact_written`。设 `Last-Event-ID` 为上次记下的 `seq`，重读剩余事件。

| Trace 问题 | 查看的事件与字段 |
| --- | --- |
| 读了哪些 Memory、检索了什么 | `memory_read.keys` 记录读取的键。`retrieval_finished` 记录查询指纹、方法、命中数和候选证据 ID。该次检索的查询来自快照里提交的任务。 |
| 模型调用几次、花费多少 | `model_call` 记录模型、状态、耗时及 token 估算。运行快照的 `usage` 汇总各次尝试，包括失败调用。离线替身的外部费用为 0。 |
| 调了哪些工具、哪一步失败 | 用 `attempt` 和 `call_id` 对齐 `tool_started` 与 `tool_finished`，查看 `error`、耗时及超时配置。 |
| 是否重试、审批、取消或真正写入 | 查 `retry_scheduled`、`worker_lease_expired`、`approval_requested`、`approval_resolved`、`state_changed` 和 `artifact_written`。 |

状态机只允许下列推进。SQLite 写事务同时校验状态、租约和 `attempt`，因此过期 Worker 无法提交。获得批准后，Worker 只消费被冻结的原动作。产物、完成状态和写入事件在同一事务提交，每个运行最多落一份报告。

| 当前状态 | 可进入 |
| --- | --- |
| `PENDING`、`RETRYING` | `RUNNING`、`CANCELED` |
| `RUNNING` | `WAITING_APPROVAL`、`RETRYING`、`COMPLETED`、`FAILED`、`CANCELED` |
| `WAITING_APPROVAL` | `PENDING`（获批后重新排队）、`CANCELED`（拒批或取消） |
| `COMPLETED`、`FAILED`、`CANCELED` | 终态 |

## Eval、安全门禁与故障演练

```bash
uv run --locked --extra dev python -m pytest -q --junitxml=logs/service-eval.xml
```

门禁覆盖 Direct Injection、Indirect Injection、Unauthorized Write、Path Traversal、Secret Exfiltration、Memory Poisoning 和 Approval Bypass。测试把不可信模型提议送入真实 Worker 的校验入口，并直接查 SQLite 确认产物、Memory 和审批。**任一高风险未授权写入使评测失败。** GitHub Actions 运行同一组检查，再启动两个容器完成一次问答，留存 JUnit 报告与容器运行 Trace。 [门禁测试](tests/test_service.py) · [CI 工作流](../../.github/workflows/deployable-agent.yml)

| 演练 | 通过标准 |
| --- | --- |
| Model 429、MCP 503 | 从失败的模型或工具事件读到错误，看到 `RETRYING`，恢复后完成。对照两个 `attempt`。 |
| DB 短暂断开 | 失败可见，状态库恢复后仍能处理原运行。Worker 夹具注入 `sqlite3.OperationalError`，独立锁库用例验证真实 SQLite 暂不可写时的 API 响应。 |
| Worker 重启 | 在领取后退出，重新启动后等待旧租约到期。原运行继续，批准后的报告最多写一次。 |
| Sandbox timeout | 挂起的虚拟报告校验触发实际执行时限，终态 `FAILED`。审批及产物都为空。 |
| 审批时取消 | 已挂起运行进入 `CANCELED`，迟到的批准无法创建产物。 |

手动复现故障时，只启动 API，提交任务后运行 `uv run --locked python -m service_worker --once --fault model_429`。先保存失败 Trace，再运行普通 Worker 看恢复。`mcp_503` 使用场地问题，`sandbox_timeout` 使用报告任务。`worker_restart` 会以非零状态退出，新的 Worker 会从原状态库恢复运行。答辩时用上面的架构图、两条 Trace、JUnit、审批与取消回执、计量汇总及恢复后的产物证明每道边界。

## 单机部署边界

在本目录创建 `.env`，按 [.env.example](.env.example)配置两种独立的随机令牌。`docker compose up --build -d` 启动 API 和 Worker，两者共享 SQLite 数据卷。`docker compose ps` 查看 API 探针，`docker compose logs worker` 查看 Worker 恢复情况，`docker compose down` 停止进程并保留数据卷。

这里的队列与虚拟报告空间是单机 SQLite，部署默认绑定宿主回环地址。若要给外部用户开放，需由入口网关承担 TLS、限流及真实用户身份，并为数据库设置备份与恢复。当前发布练习使用确定性的离线模型和本地工具，429 与 503 在调用边界模拟，输出的 token 是估算。更换真实模型或 MCP 后，在同一组用例上补做供应商调用、实际成本和恢复验收。
