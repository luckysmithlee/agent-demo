# 活动策划实战的双框架对比

两版共用活动输入、Skill 方案模板、证据校验和 MCP 连接。测试使用 OpenAI Agents SDK 0.26.2、LangGraph 1.2.25 与 MCP Python SDK 2.3.0。SDK 版由固定的离线模型根据工具历史选择下一步，图版由节点和边决定路径。

| 维度 | OpenAI Agents SDK | LangGraph |
| --- | --- | --- |
| Tool 定义 | `@function_tool` 从 Python 签名生成模型可见的工具 schema。适配函数通过共享客户端转发 MCP。 | 图节点直接调用 MCP。状态边决定执行顺序。若引入模型自主选工具，可另接 `ToolNode`。 |
| State | 读工具结果进入 SDK 消息历史，以调用 ID 对应工具回执。待审批操作保存在 `RunState`。 | `EventState` 显式声明证据、审批决定、草案回执和报告。节点输出写入检查点。 |
| Session | 示例保留单次运行的 `RunState`。多轮聊天历史可接 `SQLiteSession` 等 SDK Session。 | 示例使用 `thread_id` 定位 `InMemorySaver` 中的检查点并恢复同一线程。 |
| HITL | 写工具声明 `needs_approval=True`。宿主核对待执行参数，序列化并还原 `RunState`，批准或拒绝后交回 `Runner`。 | 审批节点调用 `interrupt`，宿主用 `Command(resume=...)` 续跑。恢复时审批节点从头执行，只在批准后的独立节点写入。 |
| Trace | `RunHooks.on_tool_start` 记录工具名和调用 ID。另记录审批暂停和恢复。SDK 自带可导出的追踪。 | `astream` 的 `updates` 显示节点与更新的字段。集中追踪可接 LangSmith。 |
| MCP | 当前用本地函数工具适配同一 MCP 客户端，以便精确控制输入和审批。SDK 也支持 `MCPServerStdio` 等原生适配器。 | 节点复用同一个 MCP 客户端和服务契约。图构造、状态和审批不依赖传输细节。 |
| 长任务 | 示例在内存保存序列化快照。跨进程续跑需将快照落盘，恢复时重建同配置的 Agent 和工具。 | 示例在内存保存一个线程。跨进程续跑可将检查点换成 SQLite 等持久化存储，并用相同线程 ID 恢复。 |
| 代码侵入性 | 业务校验保留在共享层。接入框架时要写工具签名、模型选择、Runner 生命周期及审批恢复。 | 业务校验同样放在共享层。接入时要把流程显式写成状态字段、节点和条件边。 |

两版在本地保留追踪，默认关闭发送远程追踪。跨进程续跑如果涉及写工具，还需要持久化 MCP 草案和幂等记录。[SDK 工具](https://openai.github.io/openai-agents-python/tools/) · [SDK 会话](https://openai.github.io/openai-agents-python/sessions/) · [SDK 审批](https://openai.github.io/openai-agents-python/human_in_the_loop/) · [SDK MCP](https://openai.github.io/openai-agents-python/mcp/) · [SDK Trace](https://openai.github.io/openai-agents-python/tracing/) · [LangGraph Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) · [LangGraph Checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers) · [LangGraph Streaming](https://docs.langchain.com/oss/python/langgraph/streaming)

## 实测记录

| 场景 | 两版结果 |
| --- | --- |
| 100 人、A201、2 小时 | 规则文档一致，A201 登记容量为 120 人，按选定场地估算为 3190 元。只读模式输出 `preview`。 |
| 两次都拒绝 | 两版都返回 `rejected`，审批后没有写工具执行。 |
| 两次都批准 | SDK 得到 `ok`，LangGraph 得到 `replayed`，活动编号与回执内容一致。恢复时都没有重查证据。 |
| 100 人选 B105 | `blocked`，容量或登记状态检查未通过。 |
| 100 人、A201、12 小时 | `blocked`，按规则 `doc-03`，超出 5000 元须单独审批。 |

使用 `both --save-draft --trace` 对照暂停点。SDK 在三个 `sdk_tool_start` 后发出 `approval_required`，只有批准后才出现写工具的 `sdk_tool_start`。LangGraph 先发出 `observe` 的证据更新，恢复后才从 `approval` 走到 `save` 和 `verify`。对照代码和测试入口见 [实战说明](README.md)。
