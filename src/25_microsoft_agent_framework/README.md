# 25 Microsoft Agent Framework Harness

用一个研究 Agent 回答「Workflows 和 Agent Harness 各适合什么任务？」。Agent 先列出待办和研究计划，人工确认后复用同一个 Session，调用只读工具获取两段官方资料摘要，再给出带来源的比较。 [示例代码](src/microsoft_agent_framework_practice.py)

## 官方学习路线

Agent → Tools → Sessions → Memory / Persistence → Workflows → Agent Harness → Hosting。Workflows 用显式步骤和路由编排任务，可以把 Agent 放进其中一个步骤。Harness 给单个 Agent 提供执行长任务所需的运行时能力，例如规划、待办和上下文压缩。Hosting 把 Agent 作为服务托管。 [Microsoft Learn 学习路线](https://learn.microsoft.com/en-us/agent-framework/get-started/)

## 运行实战

需要 Python 3.11 或更新版本，以及支持 OpenAI Responses API 和函数工具的模型。从仓库根目录执行下面的命令。

```bash
cd src/25_microsoft_agent_framework
python -m pip install -e '.[dev]'
export OPENAI_API_KEY='<你的 OpenAI API Key>'
export OPENAI_CHAT_MODEL='gpt-4.1-mini'
python -m microsoft_agent_framework_practice
```

1. 第一轮在规划模式下生成研究计划。查看计划和待办，再决定是否继续。
2. 输入 `y` 后进入执行模式。第二轮复用本地 Session 的对话和待办，并尝试回读文件记忆中的 `plan.md`。Agent 调用本地资料工具后给出研究简报。
3. 对照简报的来源和两轮输出。资料工具读取随示例提供的摘要，便于重复检查同一份证据。

离线测试使用模拟模型响应，无需 API 密钥。

```bash
python -m pytest -q
```

## 两类指令

| 参数 | 职责 | 示例 |
| --- | --- | --- |
| `harness_instructions` | 运行方式 | 先维护待办，再按当前模式推进，核对工具结果。 |
| `agent_instructions` | 角色和任务 | 以技术研究员的身份比较 Workflows 和 Harness，并引用资料。 |

`create_harness_agent` 先放入 Harness 指令，再放入 Agent 指令。传入自定义 `harness_instructions` 会替换默认值，示例以 `DEFAULT_HARNESS_INSTRUCTIONS` 为基础追加自己的运行规则。 [Agent Harness](https://learn.microsoft.com/en-us/agent-framework/concepts/harness)

## Harness 的运行时能力

| 能力 | 长任务中的作用 |
| --- | --- |
| Planning / execution mode 与 todo | 规划阶段建立待办并确认范围，执行阶段按待办推进。待办状态随 Session 保存。 |
| Session 与持久化 | 同一个 Session 保留多轮对话和工具状态。跨进程恢复需要应用另外保存和加载 Session。 |
| Context compaction | 本例配置了上下文和输出预算，接近预算时可压缩历史或工具输出。 |
| File memory 与 file access | 文件记忆以 Session 隔离，本实战退出时清理临时目录。通用文件访问需要显式提供文件存储。 |
| Approval | 工具审批中间件处理需要授权的调用。示例里的 `y` 确认用于允许从计划进入执行。 |
| Optional loop | 可设置继续条件与迭代上限，例如在执行模式下还有未完成待办时再次运行。本例的两轮由应用显式发起。 |
| Observability | OpenTelemetry 可用于追踪模型与工具调用。 |

固定版本的 `FileSystemAgentFileStore` 仍是实验性 API，初始化时会显示 `ExperimentalWarning`。

完整配置及 Python 示例见 [Microsoft Learn Harness 概念](https://learn.microsoft.com/en-us/agent-framework/concepts/harness) 和 [Microsoft 官方示例](https://github.com/microsoft/agent-framework/tree/main/python/samples/02-agents/harness)。
