# Agent 开发实战

用四个 Python 实战练习 Agent 的任务设计、意图路由、上下文组装和工具输出压缩。每个实战都有可运行的示例、设计文档、单元测试和离线评测。 [参考笔记](https://my.feishu.cn/docx/VytpdGqFGoX0h2xuVPfckjpDnTg)

| 实战 | 练习内容 | 入口 |
| --- | --- | --- |
| 01 活动策划 | 根据场地证据和预算生成草案，在外部操作前等待审批 | [实战](src/01_event_planner/README.md) · [设计](src/01_event_planner/docs/event-planner-design.md) |
| 02 结构化路由 | 识别 `chat`、`research` 和 `coding`，约束单个 Agent 每轮的工具权限 | [实战](src/02_router_lab/README.md) · [设计](src/02_router_lab/docs/router-design.md) |
| 03 上下文组装 | 保留系统规则和当前请求，按优先级和字符预算收录可选片段 | [实战](src/03_context_assembler/README.md) · [设计与调试清单](src/03_context_assembler/docs/context-design.md) |
| 04 工具输出压缩 | 按字符预算保留长文本首尾，从测试日志中提取错误行和尾部 | [实战](src/04_tool_result_compressor/README.md) · [设计](src/04_tool_result_compressor/docs/compression-design.md) |

## 快速开始

需要 Python 3.10 或更高版本。从仓库根目录运行活动策划示例，查看候选场地、预算和审批状态。

```bash
cd src/01_event_planner
PYTHONPATH=src python -m event_planner
```

其他实战的依赖安装和示例见上表。各 Lab 的离线评测使用本地数据。Lab 02 接入真实模型时，通过 `agent_common` 读取仓库根目录的 `.env`。 [环境变量模板](.env.example)

## 测试与评测

按对应实战的 README 安装开发依赖后，在该 Lab 目录运行：

```bash
python -m pytest -q
PYTHONPATH=src python evals/run_eval.py
```

`tests/` 检查接口和边界条件，`evals/` 用固定场景对照预期结果。Lab 02 默认对准确率、工具误触发率和 P95 延迟执行门禁。当前规则在留出集上存在已知误判，可用 `python evals/run_eval.py --no-gate` 仅生成报告。 [路由评测说明](src/02_router_lab/README.md#评测指标)
