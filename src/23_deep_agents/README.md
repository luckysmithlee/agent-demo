# 23 Deep Agents 与 Agent Harness

Deep Agents 为多步骤、长时间运行的任务提供一套可扩展的 Agent Harness。第 22 课用 LangGraph 的状态、节点和边显式定义执行路径。Deep Agents 在 LangGraph 上组装工作区、上下文管理和子任务委派，让实战可以从配置模型与工具开始。 [LangGraph 实战](../22_langgraph/README.md) · [Deep Agents 概览](https://docs.langchain.com/oss/python/deepagents/overview)

## 心智模型

```mermaid
graph TD
    I["Multimodal Input"] --> A["Agent"]
    A --> V["Vision"]
    A --> F["File Tools"]
    A --> C["Code"]
    A --> R["Retrieval"]
    V --> A
    F --> A
    C --> A
    R --> A
```

Agent 可以根据任务选择工具，读取结果，再决定下一步。图中的 Vision 依赖支持图像输入的模型，Retrieval 可以接入应用自己的文档查询工具，Code 可以由沙箱后端提供。 [定制指南](https://docs.langchain.com/oss/python/deepagents/customization) · [后端指南](https://docs.langchain.com/oss/python/deepagents/backends)

| 能力 | 在长任务中的作用 |
| --- | --- |
| File system | 通过 `read_file`、`write_file` 等工具在工作区保存证据、草稿和中间产物。文件由所选后端管理。 [后端](https://docs.langchain.com/oss/python/deepagents/backends) |
| Context management | 摘要化较早的对话，将较长的工具输出放入工作区，在后续步骤按需读取。 [概览](https://docs.langchain.com/oss/python/deepagents/overview) |
| Memory | 通过 `memory=` 加载 `AGENTS.md` 等记忆文件。文件的存续范围由后端决定。 [记忆](https://docs.langchain.com/oss/python/deepagents/memory) |
| Skills | 通过 `skills=` 注册技能目录。Agent 先看到技能描述，需要时再读取完整的 `SKILL.md`。 [技能](https://docs.langchain.com/oss/python/deepagents/skills) |
| Subagents | 把专项工作委派给使用独立上下文的子 Agent，将结果交回主 Agent。 [子 Agent](https://docs.langchain.com/oss/python/deepagents/subagents) |
| Code / sandbox integration | 配置具备执行能力的沙箱后端后，可通过 `execute` 在沙箱内运行命令。 [沙箱](https://docs.langchain.com/oss/python/deepagents/sandboxes) |
| Long-running task support | 用工作区保存阶段产物。需要跨进程恢复时，配置持久化 checkpointer，并用同一个 `thread_id` 找回运行状态。 [持久化](https://docs.langchain.com/oss/python/langgraph/persistence) |

## 最小骨架

```python
from deepagents import create_deep_agent


def search_docs(query: str) -> str:
    """接收检索词，返回供 Agent 使用的示例证据。"""
    return "[FAQ-01] 报名：活动须在开始前一天 18:00 前通过活动表单报名。"


agent = create_deep_agent(
    model="anthropic:claude-sonnet-4-6",
    tools=[search_docs],
    system_prompt="你是研究助手。先检索文档，再把证据写入 /evidence.md。",
)
result = agent.invoke({"messages": [{"role": "user", "content": "协会活动什么时候截止报名？"}]})
print(result["messages"][-1].content)
```

模型需要支持工具调用，换用其他供应商时也要配置相应凭据。API 和模型名称会随版本演进，安装与调用方式以所用版本的官方文档为准。 [官方 Quickstart](https://docs.langchain.com/oss/python/deepagents/quickstart)

## 运行实战

需要 Python 3.11 或更新版本。本章依赖 `deepagents>=0.7.44,<0.8`。以下命令从仓库根目录运行，使用 Anthropic 模型。

```bash
cd src/23_deep_agents
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
export ANTHROPIC_API_KEY="你的密钥"
python -m deep_agents_practice --model anthropic:claude-sonnet-4-6
```

实战询问协会活动的报名截止时间和签到方式。观察 Agent 如何用 `search_docs` 查找对应的 `[FAQ-01]` 和 `[FAQ-02]`，再用 `write_file` 记录原文。默认的 `StateBackend` 把 `/evidence.md` 保存在 Agent 的图状态中。CLI 打印最终答复，并在文件写入后打印其中的证据。 [示例代码](src/deep_agents_practice.py) · [后端指南](https://docs.langchain.com/oss/python/deepagents/backends)

离线测试通过脚本化模型发出工具调用，由真实 Harness 执行检索和文件写入，无需 API 密钥。

```bash
python -m pytest -q
```

## 适合的任务

- **Deep Research** 涉及多轮检索、证据汇总和报告撰写。
- **Coding Agent** 可以理解代码库，在沙箱里执行和验证修改。
- **大量文件和长任务** 可以把阶段产物写入工作区，供后续检索和恢复。
- **子 Agent 协作** 适合把相互独立的研究或检查分开委派。
- **Skill 驱动** 适合按任务加载团队的领域知识、模板和工作步骤。
