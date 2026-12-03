# 双框架技术调研实战

输入一个技术主题。两个版本各自运行 `搜索 → 整理 → 输出`，生成恰好三条结论，每条都带证据编号。共用层校验编号，并从检索结果填入标题和网址。`both` 在同一次对照中复用一份搜索结果。

## 运行

需要 Python 3.10+ 和 `uv`。从仓库根目录进入实战目录。离线示例使用 HTTP 缓存的三份固定资料，首次安装依赖后无需 API 密钥。[缓存新鲜度（RFC 9111）](https://www.rfc-editor.org/rfc/rfc9111.html#section-4.2) · [条件请求（RFC 9110）](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.2) · [Vary 响应头（MDN）](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Vary)

```bash
cd src/26_framework_comparison
uv run python -m research_compare both "HTTP 缓存" --trace
uv run python -m research_compare a "HTTP 缓存" --trace --pause
uv run python -m research_compare b "HTTP 缓存" --trace --pause
uv run --extra dev pytest -q
```

`--pause` 会在搜索完成后等待 Enter。追踪和暂停提示写到标准错误，报告以 JSON 写到标准输出。离线运行 `both` 时，`a` 和 `b` 的报告完全相同。

调研其他主题时，先在仓库根目录的 `.env` 配置 `DEEPSEEK_API_KEY`。`--live` 默认复用 Lab 05 的 Exa 公共 MCP 检索。若公共入口返回 403，可在同一个 `.env` 配置 `EXA_API_KEY`，改用 Exa Search API。两版各用相同提示词调用一次 DeepSeek，结论措辞可能不同。[Lab 05](../05_technical_research/README.md) · [Exa Search API](https://exa.ai/docs/reference/search)

```bash
uv run python -m research_compare both "Python asyncio TaskGroup 如何传播异常" --live --trace
```

## 六个维度的对照

| 维度 | A · OpenAI Agents SDK | B · LangGraph |
| --- | --- | --- |
| 代码量 | 98 行。包含固定工具顺序的模型替身和工具钩子。 | 65 行。包含状态定义、边、状态流和检查点。 |
| State 可见性 | 检索结果进入 SDK 消息历史。用 `new_items` 看工具调用与返回项，用 `interruptions` 看待审批工具。 | `ResearchState` 声明 `topic`、`evidence` 和 `report`。`get_state()` 展示已写入的字段和下一节点。 |
| Trace | `RunHooks.on_tool_start` 显示工具名与调用 ID。SDK 另有可导出的原生 spans。 | `stream_mode="updates"` 显示节点和它写入的字段。需要集中查看运行轨迹时可接 LangSmith。 |
| Resume | 给整理工具设 `needs_approval`，将 `RunState` 序列化再加载、批准，然后交回 `Runner`。 | 中断时证据已经进入检查点。用同一个 `thread_id` 提交 `Command(resume=True)`，从整理节点开头恢复。 |
| Tool integration | 用 `@function_tool` 从 Python 签名生成工具 schema，`Runner` 根据模型的工具调用执行函数。 | 搜索节点直接调用共享 Python 函数，边决定执行顺序。若要让模型选择工具，可在图里接 `ToolNode`。 |
| 学习成本 | 先理解模型如何发出工具调用、SDK 如何回填工具输出。进一步调试要读消息历史和运行状态。 | 先掌握状态、节点、边和检查点。知道一个字段由哪个节点写入后，比较容易定位停在哪一步。 |

代码量按 `wc -l src/agents_version.py src/graph_version.py` 统计，包含空行和注释。A 在两种模式都用固定的工具调用序列控制变量，`--live` 只把资料检索和结论生成切换为真实服务。两版仅输出本地追踪。这次续跑在单进程内完成，A 使用内存中的序列化文本，B 使用 `InMemorySaver`。跨进程检查点可参考 [Lab 22 的 SQLite 续跑](../22_langgraph/README.md)。

## 动手观察

1. 先运行 `both`，比较终端中的 `tool_start` 和 `graph_update`。找到检索结果流入下一步的位置。A 在工具历史中查找 `function_call_output`，B 从 `state["evidence"]` 读取。
2. 分别开启 `--pause`。A 的 `run_state` 显示 `synthesize_report` 待审批，B 的暂停快照显示 `evidence` 已存在且 `next` 是 `synthesize`。按 Enter 后，两边都只出现一次 `search`，然后完成整理。
3. 试着把暂停条件改成「可用来源少于三条」。A 从整理工具参数判断是否需要审批，B 在整理节点读取 `evidence` 后判断是否中断。找出两处判断分别从哪里读到证据。

框架实现见 [A · Agents SDK](src/agents_version.py) 和 [B · LangGraph](src/graph_version.py)。两版共用 [命令行入口](src/research_compare.py) 和 [检索与报告校验](src/research_shared.py)，对照测试在 [tests/](tests/)。

框架参考见 [Agents SDK 工具](https://openai.github.io/openai-agents-python/tools/)、[Agents SDK 审批](https://openai.github.io/openai-agents-python/human_in_the_loop/)、[Agents SDK Tracing](https://openai.github.io/openai-agents-python/tracing/)、[LangGraph Streaming](https://docs.langchain.com/oss/python/langgraph/streaming)、[LangGraph Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)、[LangGraph Checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers)、[LangGraph ToolNode](https://docs.langchain.com/oss/python/langchain/tools#tool-execution)。
