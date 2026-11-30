# 技术文章研究 Agent

输入一个技术主题，得到 5 条来源和一段基于这些来源的结论。每条来源包含标题、链接及证据支持的要点。Agent 优先找官方文档、标准、原始论文和项目维护者文章。模型用编号选择证据，程序从检索结果填回链接。

实现采用 Simple Tool Loop。模型在每轮选择检索或提交报告，程序将证据或错误返回给下一轮。评测在研究循环外运行。

## 运行

需要 Python 3.10+、仓库根目录的 DeepSeek 配置，以及能访问 DeepSeek 和 Exa 公共 MCP 服务的网络。Exa 的免密钥额度受服务方限制。

当端点为官方 DeepSeek 时，Agent 会将仓库旧模型名 `deepseek-v4.1-flash` 映射为 `deepseek-flash`。

```bash
cd src/05_technical_research
uv sync --extra dev
uv run python -m technical_research "PostgreSQL MVCC 如何影响事务隔离级别？"
```

输出 JSON。成功时 `sources` 恰好 5 项，`conclusion` 综合这 5 项证据。证据不足或服务出错时，`error` 说明原因，进程退出码为 1。每题最多发起 6 次模型请求，最后一轮用于提交报告。

## 测试与评测

```bash
uv run pytest -q
uv run python evals/run_eval.py > /tmp/technical-research-eval.json
```

评测报告保留 10 个主题的来源、结论和失败原因。

- **成功完成率**按成功主题数除以 10 计算。每个成功主题须有 5 个不同文档、每条的要点和综合结论，并至少命中 1 个题目预设的官方域名。去重会合并常见追踪链接、版本别名和同标题镜像。
- **平均 step**按所有主题的模型请求总数除以 10 计算，包含提交结论的那次请求和失败主题的请求。
- **无效 tool call 数**为所有主题内无效调用的总和。同一轮发起多个工具调用时分别计数。工具名或参数无效、查询重复、检索错误、没有新页面或在报告轮请求检索时各记为 1 次。

自动评测用预设域名检查来源，逐条证据与结论可在报告中复核。本次联网验收的检索服务、结果和复核发现见 [验收报告](evals/acceptance-report.json)。
