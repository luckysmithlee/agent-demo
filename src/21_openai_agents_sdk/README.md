# OpenAI Agents SDK 实战

让计算机协会助手回答入门问题、查询活动规则，并用同一个发布问题观察两种 Agent 编排的控制权。本文按 2026 年 12 月 2 日查阅的官方文档编写，示例基于 `openai-agents 0.26.0` 验证。 [官方快速入门](https://openai.github.io/openai-agents-python/quickstart/)

## Agent 和 Runner

官方将 `Agent` 描述为配置了指令、工具及可选运行行为的语言模型。`instructions` 指定角色和任务，`tools` 提供可调用能力，`handoffs` 声明可交接的 Agent，guardrails 校验输入或输出，`output_type` 定义结构化输出。运行行为还包括工具结果是返回模型继续处理，还是直接结束运行。 [官方 Agent 指南](https://openai.github.io/openai-agents-python/agents/)

`Runner` 调用当前 Agent 的模型，执行工具并把结果放回输入，或在交接后换用接手的 Agent，直到得到最终输出。`Runner.run_sync()` 适合普通脚本，异步代码可用 `await Runner.run()`。可以与 [第 08 课的手写 Runtime](../08_agent_runtime/README.md) 对照。 [官方运行指南](https://openai.github.io/openai-agents-python/running_agents/)

## 运行四个示例

在仓库根目录执行以下命令。需要 Python 3.10 或更高版本、OpenAI API 密钥和可访问的 OpenAI API。实战使用 SDK 默认模型，调用会产生费用。

```bash
cd src/21_openai_agents_sdk
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
export OPENAI_API_KEY="你的密钥"

python -m agents_sdk_practice basic
python -m agents_sdk_practice tool
python -m agents_sdk_practice manager
python -m agents_sdk_practice handoff
```

### 最小调用

单独运行这段代码只需 `pip install openai-agents` 并设置 `OPENAI_API_KEY`。

```python
from agents import Agent, Runner

agent = Agent(
    name="Association Assistant",
    instructions="你是计算机协会的助手。用中文准确回答，并明确标记未知事实。",
)
result = Runner.run_sync(agent, "给新成员解释一下什么是 Agent。")
print(result.final_output)
```

### 加入函数工具

`@function_tool` 读取 Python 函数的签名和文档字符串，生成模型可用的工具参数和说明。将 `tools=[get_event_rule]` 传给 `Agent`，再询问「活动公开发布前有什么要求？」。`publish` 对应「公开发布前需要负责人批准」，`budget` 对应「预算超出上限需要二次审批」，未知主题返回 `No rule found.`。示例使用虚构规则，工具仅查询数据。 [工具代码](src/agents_sdk_practice.py) · [规则查询](src/event_rules.py) · [官方工具指南](https://openai.github.io/openai-agents-python/tools/)

带工具的三个示例里，每个 Agent 都只配置一个工具或交接目标。`ModelSettings(tool_choice="required")` 让模型在首次调用时使用它。函数工具执行后，SDK 默认恢复自动选择，模型可据此整理最终回答。可以把 `required` 改成 `auto`，再观察模型是否主动调用工具。 [第 06 课的会议室查询示例](../06_agents_sdk_tool/README.md) · [官方工具选择说明](https://openai.github.io/openai-agents-python/agents/#forcing-tool-use)

### Agents as Tools 与 Handoff

`manager` 和 `handoff` 共用 `Research Agent` 以及同一个发布问题。观察输出中的 `最终 Agent`，它来自 `result.last_agent.name`。

| 模式 | 注册方式 | 本次运行流程 | 最终 Agent |
| --- | --- | --- | --- |
| Agents as Tools | 将 `research.as_tool(...)` 注册到 Manager 的 `tools` | Manager 委托 Research Agent 查证，拿到工具结果后继续答复 | `Manager` |
| Handoff | 将 `research` 注册到 Triage Agent 的 `handoffs` | Triage Agent 交接后，Research Agent 接管当前运行并直接答复 | `Research Agent` |

Handoff 默认将对话历史交给接手的 Agent，可通过输入过滤器调整。应用发起下一次独立的 `Runner` 调用时，仍由该次调用指定起始 Agent。 [官方编排指南](https://openai.github.io/openai-agents-python/multi_agent/#core-sdk-patterns) · [官方交接指南](https://openai.github.io/openai-agents-python/handoffs/) · [官方结果指南](https://openai.github.io/openai-agents-python/results/)

## 继续练习

- **Sessions** 在同一会话的多次运行之间加载和保存消息及工具结果。跨会话的用户偏好属于业务 Memory，需要独立定义保存、更新和检索策略。 [第 09 课 SDK Session](../09_agents_sdk_session/README.md) · [第 11 课协会助手](../11_association_assistant/README.md) · [官方 Sessions 指南](https://openai.github.io/openai-agents-python/sessions/)
- **Human-in-the-loop** 可用 `needs_approval=True` 让工具调用暂停等待审批，应用批准或拒绝后使用 `RunState` 恢复运行。 [官方审批指南](https://openai.github.io/openai-agents-python/human_in_the_loop/)
- **Tracing** 默认记录模型生成、工具调用、交接和护栏等事件，也可用 `custom_span()` 补充自定义事件。在 Traces 面板按 `协会 SDK 实战` 查找本次运行，比较 `manager` 的嵌套工具调用与 `handoff` 的交接记录。 [Traces 面板](https://platform.openai.com/traces) · [官方 Tracing 指南](https://openai.github.io/openai-agents-python/tracing/)
- **MCP** 让 SDK 使用 MCP Server 暴露的工具。 [第 20 课协会 MCP Server](../20_association_mcp_server/README.md) · [官方 MCP 指南](https://openai.github.io/openai-agents-python/mcp/)
- **Realtime** 使用 `RealtimeAgent` 和 `RealtimeRunner` 接入低延迟的实时音频交互。 [官方 Realtime 快速入门](https://openai.github.io/openai-agents-python/realtime/quickstart/)
- **Sandbox Agents** 适合需要处理真实文件和恢复工作区的任务。`Manifest` 声明工作区和待准备的文件，capabilities 提供文件系统与 shell 操作，`SandboxRunConfig` 选择执行后端和恢复来源。Runner 可管理沙箱的创建、恢复和清理。快照可为新沙箱提供保存过的工作区内容，已序列化的沙箱会话状态也可用于恢复会话。具体隔离范围取决于所选后端。 [官方 Sandbox 快速入门](https://openai.github.io/openai-agents-python/sandbox_agents/) · [官方 Sandbox 概念指南](https://openai.github.io/openai-agents-python/sandbox/guide/)

## 何时选 SDK

当项目希望用较少的框架抽象接入 OpenAI 模型，练习函数工具与多 Agent 编排，或把手写循环迁移到框架管理的运行时，可以从 `Agent` 和 `Runner` 开始。需要实时音频或管理文件工作区时，可继续接入 Realtime 或 Sandbox Agents。业务规则留在 service 或 domain 层，`instructions` 描述模型该怎么做，`@function_tool` 将业务接口适配成模型可调用的工具。本课把规则查询保存在 `event_rules.py` 中。

## 离线测试

```bash
python -m pytest -q
```

测试用固定模型响应驱动真实 Runner，检查规则工具的结果以及 Manager 和 Handoff 各自由谁结束。测试关闭 Tracing，无需 API 密钥。
