# 协会工具包设计决策

## 背景

把协会运营会用到的五个动作——查资料、查会议室、估预算、建草案、发布活动——包装成 Agent 可调用的 Tool。业务逻辑刻意简单，重点是 Tool 层的三条横切约束：参数用 Pydantic 校验、每次调用有 JSON 日志、写操作带幂等键；此外发布必须经人审批。文档、会议室和价目全部是本地虚构样例，运行时不访问网络，也不发送任何通知。

## 决策

### 1. 策略放在注册表，而不是散落在处理器里

每个 `Tool` 带两个标记：`mutating`（会改状态，必须带幂等键）和 `requires_approval`（执行前必须审批）。`Toolkit` 只看这两个标记决定流程分支，处理器里没有一处"是否需要审批"的判断，新增工具时只需在注册处声明。

| 工具 | mutating | requires_approval | 幂等键 |
| --- | --- | --- | --- |
| `search_docs` | 否 | 否 | 不需要 |
| `get_room` | 否 | 否 | 不需要 |
| `estimate_budget` | 否 | 否 | 不需要 |
| `create_event_draft` | 是 | 否 | 必须 |
| `publish_event` | 是 | 是 | 必须 |

`requires_approval=True` 却没有 `mutating=True` 的 Tool 会在构造时报错：只读操作没有东西需要审批，这种组合几乎一定是写错了。

### 2. 校验顺序：参数 → 幂等 → 审批 → 执行

- Pydantic 校验放在幂等检查之前：非法参数不应占用或命中任何幂等记录。
- 缺少幂等键放在审批之前：这是调用方的格式错误，不应惊动审批人。评测案例 `publish-without-key-fails-before-asking-the-approver` 断言 `approver_consulted == 0`。
- 幂等命中放在审批之前：已批准并执行过的请求重试时直接返回结果，不应再申请一次审批。

### 3. Pydantic 约束的取舍

- 参数模型统一 `extra="forbid"`：模型幻觉出的参数直接报错，而不是被静默丢弃；`frozen=True` 保证日志里记录的参数与处理器收到的是同一份。
- `RoomId` 用 `BeforeValidator` 去空白并转大写，再做 `pattern` 校验。注意 `Annotated` 的顺序：`BeforeValidator` 要写在 `StringConstraints` 之后才会先执行，而且这样 JSON Schema 仍保留 `pattern`，可供 function calling 使用。
- `start_at` 用 `AwareDatetime`：服务器与本地时区不同时，"14:00"会产生歧义。
- `duration_hours` 限定为 0.5 的整数倍，避免无法与小时费率对齐的取值。
- 容量、档期属于业务规则，不放进 schema：它们由处理器判断并抛 `ToolError`。两类失败在结果里分别体现为 `status="invalid"` + `code="validation"` 与 `status="error"` + 具体业务 `code`，调用方可以区分"参数写错了"和"这个房间坐不下"。

### 4. 三态审批

`Approver.decide()` 返回 `approved` / `rejected` / `pending`：

- `approved`：立即执行，`approval_id` 写入结果和草案记录。
- `rejected`：返回 `rejected`，不写任何状态，也不占幂等键。
- `pending`：登记 `PendingApproval`，并用 `state="pending"` 的幂等记录占住幂等键——同一请求重试时返回同一个 `approval_id`，不会开出第二条申请。审批人稍后通过 `resolve_approval()` 处理：批准则执行并把记录改为 `completed`，拒绝则删除记录。

每条申请只能处理一次，重复处理抛 `UnknownApprovalError`；这是编排层的调用错误，不属于工具调用结果。审批决定写入日志时带上 `decided_by`（审批人类名或 `resolve_approval` 的 `actor`）。Toolkit 不阻塞等待审批人，因为 Agent 循环通常不能挂起线程等输入。

### 5. 幂等键语义

幂等记录保存 `tool`、`fingerprint`、`state`、`result`、`approval_id`。指纹是 `sha256(工具名 + 按键排序的参数 JSON)`，参数顺序不同仍视为同一请求，跨进程重启也稳定。记录有四种状态：`pending`（等待审批）、`in_progress`（已开始执行，结果未定）、`completed`（已有结果）、以及"不存在"（已释放）。

- 同键、同指纹、`completed` → `replayed`，返回上次结果，处理器不再执行。
- 同键、同指纹、`pending` → `pending_approval`，返回同一 `approval_id`。
- 同键、同指纹、`in_progress` → `error` / `in_progress`，不再次执行。见第 9 节。
- 同键、不同指纹 → `invalid` / `idempotency_conflict`；跨工具复用同一个键同样算冲突。
- 处理器抛 `ToolError` → 删除记录，允许修正参数后用同一个键重试。前提是处理器先检查全部规则再写状态，`create_event_draft` 与 `publish_event` 都遵守这一约定。
- 审批被拒绝 → 删除记录。

存储通过 `Store` 接口注入：测试和评测用 `MemoryStore`，演示脚本用 `JsonFileStore`，因此第二次运行演示时同一键仍能命中。

### 6. JSON 日志

三种事件，每行一个 JSON 对象，追加写入 `runs/toolkit.jsonl`：

- `tool.call`：每次调用恰好一条，无论成功、拒绝还是失败。字段包括 `call_id`、`tool`、`status`、`args`、`result`、`error`、`approval_id`、`idempotency_key`、`duration_ms`。
- `approval.requested` / `approval.decided`：用 `call_id` 与对应的 `tool.call` 关联。

`JsonLogger.records` 保存的内容与文件中的行完全一致（先序列化再反解析），测试断言与审计看到的是同一份视图。

### 7. 结果状态

`ToolOutcome.status` 六态：`ok`、`replayed`、`pending_approval`、`rejected`、`invalid`（调用方错误）、`error`（业务规则不满足）。预期内的失败不抛异常，Agent 循环拿到结构化结果后可以修正参数重试；未知异常照常抛出，避免把程序错误伪装成"工具失败"。

### 8. 评测

12 个场景覆盖自动执行、缺键、业务规则（含开始时间在过去）、审批三态、重复申请、重复发布、幂等回放与冲突、校验失败，并核对 `trace_id` 与 `attempts` 字段。每次调用的预期用子集比较（只写关心的字段），终态里写了的字段精确比较；`${0.result.event_id}` 引用前序调用的实际值，`"$draft": true` 展开公共草案参数。任一案例失败时报告字段路径并返回退出码 1。

### 9. 超时与重试

- 每个 `Tool` 声明 `timeout_s`（默认 5 秒），Toolkit 把处理器提交到单线程池并 `future.result(timeout=...)`。超时返回 `status="error"`、`code="timeout"`，`duration_ms` 记录实际等待时间。
- 写操作在执行前先把幂等记录占为 `in_progress`。超时后处理器可能仍在后台运行，因此保留 `in_progress`，并给 future 挂回调：处理器结束时把结果落回记录（`tool.late_completion`），业务错误则释放记录（`tool.late_error`）。这期间用同一键重试会得到 `in_progress` 而不是再次执行，避免双写；回调落完结果后再重试则得到 `replayed`。
- `ToolErrorInfo.retryable` 标明错误是否值得重试。只读工具超时为 `True`；写操作超时为 `False`（结果未知，必须等后台收尾后用同一键取回）；参数错误、审批拒绝、业务规则错误都是 `False`。
- `call(max_attempts=N)` 只对 `retryable=True` 的错误重试，`N` 含首次执行，硬上限 `MAX_ATTEMPTS=5`，超出直接抛 `ValueError`。每次重试写一条 `tool.retry` 日志，`ToolOutcome.attempts` 记录实际执行次数。`retry_backoff_s` 可配置线性退避，默认 0 方便测试。

### 10. 结果大小

`limit_result()` 把结果 JSON 序列化后与 `max_result_chars`（默认 4000）比较，超出则替换为 `{"truncated": true, "total_chars": N, "preview": "..."}`，并在 outcome 与日志上标记 `result_truncated`。预览按"包装后整体长度"收缩，保证交付结果序列化后不超过上限——预览中的引号再次序列化会膨胀，按字符数截会失真。模型看到 `truncated` 应缩小范围（如减小 `limit`）重新查询。日志里也只写截断后的版本。

### 11. trace 与日志字段

每条 `tool.call` 记录含 `call_id`（单次尝试）、`trace_id`（编排层传入，一轮 Agent 交互一个）、`attempt`、`status`、`args`、`result`、`error`、`result_truncated`、`approval_id`、`idempotency_key`、`duration_ms`。审批事件 `approval.requested` / `approval.decided` 带同一个 `call_id` 和 `trace_id`，重试事件 `tool.retry` 带上一尝试的 `call_id`。用 `trace_id` 筛选 JSONL 即可还原一轮交互里的全部调用与审批。

## Tool 审查清单对照

| 清单项 | 落地位置 |
| --- | --- |
| 名称是一眼能懂的动词 | 五个工具均为 `动词_名词`：`search_docs`、`get_room`、`estimate_budget`、`create_event_draft`、`publish_event` |
| Description 明确边界 | `build_tools()` 里每条 description 都写了"不做什么"（不联网、不预订、不含餐饮、不发真实通知） |
| 参数 schema 严格 | `schemas.py`：`extra="forbid"`、长度/范围/格式约束、`AwareDatetime` |
| 服务端二次校验 | Toolkit 在边界重新 `model_validate`；处理器再查依赖时钟与数据的规则（`start_in_past`、容量、档期、`already_published`） |
| timeout | `Tool.timeout_s` + 线程池 `future.result(timeout)`；超时返回 `code=timeout` |
| 错误可分类 | `status` 六态 + `error.code` + `error.retryable` |
| retry 有上限 | `call(max_attempts=1..5)`，只重试 `retryable` 错误，每次写 `tool.retry` 日志 |
| 写操作幂等 | `mutating` 工具强制 `idempotency_key`；指纹匹配后 `replayed`，冲突拒绝；`in_progress` 防双写 |
| 高风险动作审批 | `requires_approval=True` 的 `publish_event` 必须经 `Approver`；三态决定 + `resolve_approval` |
| result 大小受控 | `limit_result()` 按字符上限截断为预览并标记 `result_truncated` |
| 有 trace | 每条日志带 `call_id` / `trace_id` / `attempt` / `duration_ms`；审批事件按 `call_id` 关联 |

## 未决问题

- **日志脱敏**：结果体积已由 `limit_result()` 控制，但 `args` 与 `result` 仍原样写入；接入真实数据后需要对个人信息脱敏。
- **线程不可终止**：Python 无法安全杀掉超时后仍在跑的线程，只能靠 `in_progress` 占键 + 回调收尾；处理器若卡在 I/O 上会一直占着单线程池。生产中应把超时处理下推到真正的外部调用（HTTP 客户端超时）。
- **`in_progress` 过期**：进程崩溃时记录会永远停在 `in_progress`；需要 TTL 或人工释放入口。
- **重试退避**：目前是固定线性间隔，无抖动；面对真实服务应改为指数退避 + jitter，并只对幂等/只读操作自动重试。
- **幂等记录过期**：记录永不过期，长期运行会无限增长；需要 TTL 清理或存储上限。
- **挂起审批的持久化**：`PendingApproval` 只在进程内，重启后丢失；可序列化到 `Store` 并增加审批过期时间。
- **并发**：`JsonFileStore` 无锁，同一幂等键的并发请求可能重复执行；需要原子的 check-and-set 或单写者。
- **审批权限**：任何 `Approver` 都能批准任何申请；应按工具、金额或场地分级授权。
- **真实外部动作**：`publish_event` 只改本地状态；接入通知服务时需要 outbox 模式、失败重试和更完整的审计。
- **与模型对接**：`Toolkit.specs()` 已输出 JSON Schema，但 `idempotency_key` 和 `trace_id` 应由编排层生成而不是交给模型，`requires_approval` 也需要映射到具体框架的审批机制。
