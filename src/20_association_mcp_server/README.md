# 协会 MCP Server 实战

本实战使用 Python 3.10 或更高版本，练习分层、权限控制与审批。初次使用 MCP 时，可以参考最小示例。 [第 19 课入门示例](../19_mcp_server/README.md)

**Host** 是运行 Agent、管理用户权限并呈现审批的应用。Host 通过 **Client** 发现和调用 **Server** 提供的能力。**Tool** 执行操作并返回结果，**Resource** 用 URI 标识可读取的数据，**Prompt** 提供可选用的消息模板。 [MCP 架构](https://modelcontextprotocol.io/docs/learn/architecture)

本实战使用 Python SDK v2 的 `MCPServer` 和 `Client`。2026-07-28 版 MCP 核心取消了协议级 `initialize` 握手和会话依赖，请求携带所需的版本与能力信息。业务状态仍可保存在服务端。Extensions Framework 把更高层的能力留给扩展，MCP Apps 用于交互界面，Tasks 用于长时间运行的工作。 [SDK v2 迁移指南](https://github.com/modelcontextprotocol/python-sdk/blob/v2.3.0/docs/migration.md) · [协议 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28) · [MCP Apps](https://github.com/modelcontextprotocol/ext-apps) · [Tasks 扩展](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/2026-07-28/docs/seps/2663-tasks-extension.mdx)

### 分层和工具权限

`club_server.py` 是 MCP 适配层，负责注册工具、参数和结果。`club_service.py` 是应用服务，负责调用编排与审批。业务规则、预算计算和存储由 [第 7 课协会工具包](../07_association_toolkit/README.md) 提供，本例接入进程内存储。

| 工具 | 最低角色 | 行为 |
| --- | --- | --- |
| `search_club_docs(query)` | `reader` | 检索协会文档，只读 |
| `get_room_status(room_id)` | `reader` | 查询场地状态，只读 |
| `estimate_budget(attendees, hours)` | `reader` | 计算预算，只读 |
| `create_event_draft(...)` | `organizer` | 写入内部草案，可自动执行。重试时沿用原 `idempotency_key` |
| `publish_event(event_id)` | `publisher` | 提交审批，获批后将草案标记为已发布。审批中或发布成功后的重试会返回已有结果 |

`publisher` 继承 `organizer` 的能力，`organizer` 继承 `reader` 的能力。三个只读工具的 `readOnlyHint` 用于能力描述，角色允许列表决定实际能发现和调用的工具。实战从受信任的启动配置读取角色，默认是 `reader`。在多用户系统中，可信运行环境可根据已验证的用户、角色、当前任务和部署环境计算允许列表。

资源提供 `club://rules/{name}` 和 `club://templates/{name}`，例如 `club://rules/publish` 和 `club://templates/event-notice`。`event_review(event_id)` 返回一条活动审核提示，供 Host 组织审核。

### 运行和审批

从仓库根目录执行以下命令，用 MCP Inspector 连接本地服务。默认可调用三个只读工具。Inspector 依赖 Node.js 提供的 `npx`。

```bash
cd src/20_association_mcp_server
uv run mcp dev club_server.py
```

可信 Host 也可以通过 stdio 启动服务，例如为 `uv run mcp run club_server.py` 设置 `CLUB_MCP_ROLE=organizer` 或 `CLUB_MCP_ROLE=publisher`。使用 pip 的读者可在本实战目录执行 `python -m pip install ../07_association_toolkit '.[dev]'`。

工具把业务状态写入 `structured_content.status`，把执行结果写入 `structured_content.result`。超时等业务错误带有 `error.code`，例如 `timeout`。发布是模拟操作，活动和审批记录保存在当前进程内。发布工具先返回 `pending_approval` 和 `approval_id`，可信 Host 验证审批人的身份，再通过应用服务提交并记录决定与审批人。

下例展示从草案、审批到重试的完整流程，可在本实战目录保存为 Python 脚本并用 `uv run python <脚本名>` 执行。

```python
import asyncio
from datetime import datetime, timedelta, timezone

from mcp import Client

from club_server import create_server
from club_service import ClubService


async def main():
    service = ClubService()
    async with Client(create_server(service, role="publisher")) as client:
        draft = await client.call_tool("create_event_draft", {
            "title": "协会分享会",
            "room_id": "A201",
            "start_at": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
            "hours": 2,
            "attendees": 20,
            "idempotency_key": "share-meetup-draft",
        })
        event_id = draft.structured_content["result"]["event_id"]
        pending = await client.call_tool("publish_event", {"event_id": event_id})
        assert pending.structured_content["status"] == "pending_approval"

        # 模拟可信 Host 已收到人工批准。
        approval_id = pending.structured_content["approval_id"]
        await service.resolve_publish_approval(approval_id, "approved", actor="course-reviewer")

        repeated = await client.call_tool("publish_event", {"event_id": event_id})
        assert repeated.structured_content["result"]["status"] == "published"


asyncio.run(main())
```

### 信任边界

- **Server 和连接。** Host 审核 Server 来源、固定可信启动路径或连接地址。使用远程授权时，按 MCP 授权规范核对 OAuth 发行方、受众、重定向地址和最小权限范围。 [MCP 安全最佳实践](https://modelcontextprotocol.io/specification/2026-07-28/basic/security_best_practices)
- **工具元数据和内容。** Tool description、Tool output、Resource 和 Prompt 都可能来自恶意或被替换的 Server。Host 把它们作为外部输入处理，执行参数和结果校验，审批以可信应用状态为准。对即将发送的参数做最小化和脱敏，避免外传用户数据。
- **角色和副作用。** 授权由可信 Host 或服务端安全策略建立。Agent 可查看审批状态和发布结果，审批决定由 Host 的受信任入口提交。用固定的发布幂等键配合审批，避免重复副作用。

Runtime 可以把自己的运行事件交给前端显示，例如在 `approval.required` 时显示审批请求。前端收到事件后，审批决定仍走前述可信入口。

```mermaid
graph TD
  R[Runtime] --> E1[run.started]
  R --> E2[plan.updated]
  R --> E3[tool.started]
  R --> E4[tool.completed]
  R --> E5[approval.required]
  R --> E6[artifact.created]
  R --> E7[run.completed]
  E1 & E2 & E3 & E4 & E5 & E6 & E7 --> UI[Frontend]
```

### 进程内测试

推荐用 SDK 的进程内 `Client` 测试真实的 MCP 能力发现、参数处理和结果转换。测试无需监听端口或启动子进程，省去启动时间，适合直接在 CI 运行。 [Python SDK 快速开始](https://github.com/modelcontextprotocol/python-sdk/blob/v2.3.0/docs/get-started/index.md)

```python
import pytest
from mcp import Client

from club_server import create_server


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_get_room_status():
    async with Client(create_server()) as client:
        result = await client.call_tool("get_room_status", {"room_id": "A201"})
        assert result.structured_content["status"] == "ok"
        assert result.structured_content["result"]["room"]["room_id"] == "A201"
```

在本实战目录执行 `uv run --extra dev python -m pytest -q`。测试覆盖正常参数、缺少参数、参数越界、权限不足、重复发布、拒绝审批和工具超时。

### 本篇检查清单

- [ ] 能解释 Host、Client 和 Server 的职责。
- [ ] 能选择 Tool、Resource 或 Prompt 表达不同的能力。
- [ ] 知道 2026-07-28 版 stateless core 如何处理协议请求。
- [ ] 能用 Python SDK v2 的 `MCPServer`，并识别 v1 `FastMCP` 教程的版本差异。
- [ ] 能把 MCP 适配层、应用服务、领域逻辑和存储分开。
- [ ] 能按权限过滤 Tool 的发现和调用。
- [ ] 能区分自动写草案和发布前人工审批。
- [ ] 能用进程内 Client 测试正常、异常和重试路径。
- [ ] 能把 Tool output 当作不可信输入处理。
