# OpenAI Agents SDK Tool 实战

用会议室查询练习“事实不能猜，必须通过工具获取”。`get_room_status` 根据编号返回容量和可用状态，编号不存在时返回未找到；Agent 根据工具结果判断能否容纳指定人数。数据是代码中的虚构示例，不代表真实或实时场地状态，也不执行预订。

`@function_tool` 根据函数签名和文档字符串生成工具描述及参数 schema；`Agent` 注册工具并约束回答；`Runner.run_sync` 执行模型与工具的交互。`ModelSettings(tool_choice="required")` 强制首次模型调用使用工具，SDK 在工具调用后默认恢复自动选择，使模型可以整理回答。提示词和工具选择不能保证模型绝不误述结果；生产场景应连接可信数据源，并对最终结果进行验证。

## 运行

需要 Python 3.10 或更高版本、OpenAI API 密钥和可访问的 OpenAI API。运行会产生模型调用费用；本示例使用 SDK 默认模型与默认认证，不读取项目的 DeepSeek 配置。

```bash
cd src/06_agents_sdk_tool
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
export OPENAI_API_KEY="你的密钥"
python -m venue_tool
```

示例查询 A201 是否可容纳 100 人以及是否可用。可修改 `src/venue_tool/__main__.py` 中的问题，尝试 B105 或不存在的编号；若缺少编号，强制工具调用可能导致模型猜测工具参数，因此这个例子只适合包含明确编号的查询。

## 离线测试

```bash
pytest -q
```

测试通过 SDK 工具入口检查编号规范化、两种可用状态和未知编号，并检查 Agent 强制调用工具的配置；无需 API 密钥，不验证真实模型回答。
