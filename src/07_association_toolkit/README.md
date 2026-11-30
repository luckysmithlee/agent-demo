# Tool 实战：构建协会工具包

把协会运营的五个动作包装成 Agent 可调用的 Tool：`search_docs`、`get_room`、`estimate_budget`、`create_event_draft` 自动执行，`publish_event` 必须经审批。所有参数用 Pydantic 校验，每次调用写一条带 `trace_id` 的 JSON 日志，写操作必须带幂等键；每次执行有超时、只对可重试错误做有限重试，超长结果自动截断成预览。文档、会议室和价目都是代码中的虚构样例；运行时不访问网络，不预订场地，也不发送通知。

## 工具与约束

| 工具 | 写操作 | 需审批 | 说明 |
| --- | --- | --- | --- |
| `search_docs(query, limit=5)` | 否 | 否 | 按关键词搜索本地知识库，返回标题、摘要、得分和命中词 |
| `get_room(room_id)` | 否 | 否 | 容量、小时费率、档期和设备；编号不存在返回 `room_not_found` |
| `estimate_budget(attendees, duration_hours, room_id=None)` | 否 | 否 | 场地费 + 茶歇 15 元/人 + 物料 8 元/人 + 10% 应急预留（向上取整） |
| `create_event_draft(title, room_id, start_at, duration_hours, attendees, budget_cap_yuan=None, agenda=[], notes="")` | 是 | 否 | 校验档期和容量，保存草案并附带预算估算 |
| `publish_event(event_id)` | 是 | 是 | 发布草案；重复发布返回 `already_published` |

`Toolkit.call()` 的流程固定为：查工具 → Pydantic 校验 → 幂等检查 → 审批 → 执行（超时控制、有限重试）→ 记录。预期内的失败以 `ToolOutcome.status` 返回而不抛异常：`ok`、`replayed`（命中幂等记录）、`pending_approval`、`rejected`、`invalid`（调用方错误）、`error`（业务规则不满足）。错误带 `code` 和 `retryable`；`call(..., trace_id="turn-1", max_attempts=3)` 可指定追踪标识与尝试上限（默认 1，硬上限 5）。

```python
from association_toolkit import JsonLogger, MemoryStore, ScriptedApprover, Toolkit, build_tools

toolkit = Toolkit(
    build_tools(drafts=MemoryStore()),
    approver=ScriptedApprover(["pending"]),
    logger=JsonLogger(),
    idempotency=MemoryStore(),
)

toolkit.call("get_room", {"room_id": "a201"}, trace_id="turn-1")                   # ok，编号清洗为 A201
draft = toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="draft-1")  # ok
toolkit.call("create_event_draft", DRAFT_ARGS, idempotency_key="draft-1")          # replayed，不重复创建

pending = toolkit.call("publish_event", {"event_id": draft.result["event_id"]},
                       idempotency_key="publish-1")                              # pending_approval
toolkit.resolve_approval(pending.approval_id, "approved", actor="秘书长")          # ok
```

审批人通过 `Approver` 接口注入：`ScriptedApprover` 按脚本返回决定，`StaticApprover("pending")` 把申请全部挂起，`ConsoleApprover` 在终端询问 `y / n / p`。挂起的申请可用 `toolkit.pending_approvals()` 查看，批准后由 `resolve_approval()` 执行；每条申请只能处理一次。

## 运行演示

需要 Python 3.10+ 和 [uv](https://docs.astral.sh/uv/)。演示把草案、幂等记录和日志写到 Lab 目录的 `runs/`（已被 `.gitignore` 忽略）。

```bash
cd src/07_association_toolkit
uv sync --extra dev
uv run python -m association_toolkit                # 非交互：申请挂起后由脚本批准
uv run python -m association_toolkit --fresh        # 清空 runs/ 后重新运行
uv run python -m association_toolkit --interactive  # 发布前在终端询问审批人
```

演示依次执行前四个工具、用同一幂等键重复创建草案、提交发布并处理审批、再换新键尝试重复发布。第二次运行（不加 `--fresh`）时，创建和发布都会命中上次运行的幂等记录而显示 `replayed`；换新键的发布会进入审批，批准后被业务规则以 `already_published` 拒绝。每一步的输出就是 `ToolOutcome` 的 JSON 视图，末尾打印本次运行的日志行。

## 设计与离线评测

设计文档说明策略标记、校验顺序、三态审批、幂等语义、超时与重试、结果截断、trace 字段、审查清单逐项对照，以及尚未解决的问题。 [工具包设计](docs/toolkit-design.md)

在 Lab 目录运行以下命令，用 12 个场景验收自动执行、缺幂等键、业务规则（含开始时间在过去）、审批三态、重复申请、重复发布、幂等回放与冲突、参数校验失败，并核对 `trace_id` 与重试次数。评测逐项核对每次调用的状态与关键字段，以及草案状态、幂等记录和日志事件序列；任一案例未通过时，报告列出字段路径并返回退出码 `1`。 [评测数据](evals/toolkit_cases.jsonl)

```bash
PYTHONPATH=src python evals/run_eval.py
```

## Tool 审查清单对照

| 清单项 | 落地位置 |
| --- | --- |
| 名称是动词 | 五个工具均为 `动词_名词` |
| Description 明确边界 | 每条 description 写明"不做什么" |
| 参数 schema 严格 | `extra="forbid"`、长度/范围/格式约束、时区感知时间 |
| 服务端二次校验 | 边界重新校验；处理器再查依赖时钟与数据的规则 |
| timeout | `Tool.timeout_s` 默认 5 秒，超时返回 `code=timeout` |
| 错误可分类 | `status` 六态 + `error.code` + `error.retryable` |
| retry 有上限 | `max_attempts ≤ 5`，只重试可重试错误，每次写 `tool.retry` 日志 |
| 写操作幂等 | 强制 `idempotency_key`，指纹冲突拒绝，`in_progress` 防双写 |
| 高风险动作审批 | `publish_event` 必须经 `Approver`，三态决定，批准后才执行 |
| result 大小受控 | 超过 `max_result_chars` 截断为预览并标记 `result_truncated` |
| 有 trace | 日志带 `call_id` / `trace_id` / `attempt` / `duration_ms` |

## 测试

```bash
uv run pytest -q
```

`tests/` 覆盖参数边界、五个处理器的业务规则、Toolkit 的审批与幂等分支、超时与重试上限、写操作超时后的 `in_progress` 收尾、结果截断、trace 透传、JSON 日志记录、文件与内存存储、三种审批人；全部离线运行。

## 目录结构

```
association-toolkit/
├── README.md
├── pyproject.toml
├── docs/                 # 设计决策与未决问题
├── evals/                # 场景数据与评测脚本
├── src/association_toolkit/
│   ├── schemas.py        # 参数与结果的 Pydantic 模型
│   ├── tools.py          # Tool、ToolError 与五个处理器
│   ├── toolkit.py        # 统一入口：校验 → 幂等 → 审批 → 执行（超时/重试/截断）→ 日志
│   ├── approval.py       # Approver 接口与三态决定
│   ├── storage.py        # Store：内存 / JSON 文件
│   ├── jsonlog.py        # JSONL 日志
│   └── data.py           # 虚构文档、会议室、价目
└── tests/
```
