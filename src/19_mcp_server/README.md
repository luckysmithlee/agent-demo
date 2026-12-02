# 第一个 MCP Server

用官方 MCP Python SDK 的 `MCPServer` 把三个 Python 函数注册为 MCP 能力。示例使用 Python 3.10 或更高版本，已在 SDK 2.3.0 上验证，无需模型 API key。 [SDK 2.3.0](https://pypi.org/project/mcp/2.3.0/)

## 启动 Inspector

从仓库根目录执行以下命令。`uv run` 会安装本实战声明的依赖，`mcp dev` 通过标准输入输出（stdio）将 MCP Inspector 连接到本地服务。Inspector 需要 Node.js 提供的 `npx`，以及可在 `PATH` 中找到的 `uv`。 [官方 CLI 文档](https://py.sdk.modelcontextprotocol.io/v2/run/)

```bash
cd src/19_mcp_server
uv run mcp dev server.py
```

如果用 pip 管理依赖，在已激活的 Python 虚拟环境中进入本实战目录，再执行：

```bash
python -m pip install "mcp[cli]"
mcp dev server.py
```

MCP 客户端也可以用 `mcp run server.py` 启动服务并通过 stdio 连接。该命令无需 Node.js。

## 在 Inspector 中调用

打开终端给出的地址，点击 **Connect**，然后试用 [server.py](server.py) 中的三个入口。

| MCP 能力 | 操作 | 预期结果 |
| --- | --- | --- |
| 工具 | 在 **Tools** 调用 `add`，传入 `a=1`、`b=2` | 结构化结果为 `{"result": 3}` |
| 资源模板 | 在 **Resources** 列出模板，填入 `name=budget`，读取 `club://rule/budget` | `预算超过指定额度需要二次审批。` |
| 提示词 | 在 **Prompts** 获取 `summarize`，传入 `text=活动已通过审核。` | 返回一条用户消息，包含三点摘要指令和原文 |

`add` 的类型注解用于生成工具的参数模式。资源模板中的 `{name}` 对应 `rule` 的参数，也可以传入 `publish` 读取发布规则。`summarize` 返回可交给模型的提示词，摘要由使用该提示词的客户端生成。

## 测试

在本实战目录运行 `uv run --extra dev python -m pytest -q`。测试通过 SDK 的内存客户端发现并调用这三个入口，无需启动 Inspector。
