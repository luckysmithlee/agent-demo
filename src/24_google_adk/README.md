# 24 Google ADK 2.x 工作流运行时

两个示例共用同一个会议室查询函数。Gemini Agent 根据用户问题决定何时调用工具，Workflow 根据工具数据选择下一步。实验固定使用 `google-adk==2.15.1`，这是 2026 年 12 月 2 日核对时的 Python 最新稳定版。 [PyPI](https://pypi.org/project/google-adk/2.15.1/)

## 安装

需要 Python 3.11 或更新版本。在仓库根目录执行。安装 SDK 本身可用 `pip install google-adk`。以下命令安装本实验固定的版本和测试依赖。

```bash
cd src/24_google_adk
python -m pip install -e '.[dev]'
```

## 用 Gemini 调用工具

示例按官方 Python Quickstart 的写法定义 `root_agent`，选用 `gemini-flash-latest`，并用 `tools=[get_current_room]` 注册普通 Python 函数。输入「A201 会议室可用吗？」可以观察模型如何生成工具参数，以及怎样根据返回值回答。 [示例代码](src/room_agent/agent.py) · [Python Quickstart](https://adk.dev/get-started/python/)

```bash
export GOOGLE_GENAI_USE_VERTEXAI=FALSE
export GOOGLE_API_KEY='<你的 Gemini API Key>'
adk run src/room_agent
```

也可以在同一目录运行 `adk web src`，在本地界面选择 `room_agent` 并查看工具调用。Web UI 用于本地开发与调试。生产部署使用 ADK 支持的部署路径。 [Web 界面](https://adk.dev/runtime/web-interface/) · [部署](https://adk.dev/deploy/)

## 运行离线 Workflow

工作流把查询和筛选声明为图节点。查询节点用 `Event(route=..., output=...)` 选择出边并把数据传给下一个节点。末端节点返回面向用户的 `message` 和可供程序读取的结构化 `output`。 [示例代码](src/room_workflow/agent.py) · [Graph Workflows](https://adk.dev/graphs/)

```mermaid
flowchart LR
    start([开始]) --> lookup[查询示例数据]
    lookup -->|candidate| keep[列为候选]
    lookup -->|skip| skip[说明原因并跳过]
```

```bash
adk run src/room_workflow
```

在 CLI 提示符中输入 `A201`、`B105` 或 `Z999`，分别观察可用、不可用和未收录的结果。输入 `exit` 退出，再运行 `python -m pytest -q`。工作流和测试仅执行本地函数，无需模型或 API 密钥。

## ADK 2.0 的执行语义

ADK 2.0 引入基于图的 Workflow Runtime，Agent、工具与函数都可以作为节点执行。Python、TypeScript 和 Go 均已发布 2.0。迁移 1.x 项目时，按 2.x 文档核对节点执行、会话事件和错误处理。 [ADK 2.0 与迁移说明](https://adk.dev/2.0/)

- **Graph-based workflows** 预先声明节点与边，运行时用明确的路由信号选择路径。 [图工作流](https://adk.dev/graphs/)
- **Dynamic workflows** 用代码按运行时数据调用节点，可表达循环和复杂分支。 [动态工作流](https://adk.dev/graphs/dynamic/)
- **Collaborative workflows** 由协调 Agent 委派任务给多个子 Agent，并利用返回结果继续执行。 [协作工作流](https://adk.dev/workflows/collaboration/)

工具可以用 `not_found` 表示查询完成但没有记录。遇到运行失败时，只捕获能具体处理的异常。用宽泛的 `except Exception` 吞掉失败，会让运行时看不到异常，配置的 `RetryConfig` 也无法据此重试。捕获 `BaseException` 还可能截获 `NodeInterruptedError`，破坏等待人工输入的暂停机制。 [Python 迁移说明](https://adk.dev/2.0/#adk-python-1x-compatibility) · [重试与超时](https://adk.dev/graphs/retry/)

ADK 适合需要显式流程编排、Google Cloud 部署、A2A 跨 Agent 协作、Live Agent 双向流式交互，或希望通过多语言 SDK 覆盖开发、评测、部署和观测的项目。 [ADK 文档](https://adk.dev/)
