# 三工具 Agent Runtime

手写一个模型决策与工具执行的闭环：从本地笔记搜索、读取证据，把学习卡片保存到 workspace，然后汇报执行状态。`search_notes(query)` 和 `read_note(note_id)` 只读；`save_report(title, content)` 仅能写入指定 workspace。

每轮构建上下文，校验模型输出的 `Decision`，再对工具名和参数做权限检查、执行并将观察结果反馈给模型。最多 8 轮、12 次工具调用、30000 个上下文字符；单次工具结果最多 4000 字符，相同调用最多执行两次。工具默认超时为 2 秒，超时后终止工具进程，模型仍可根据观察结果重试或说明失败。结构化日志不包含笔记正文。

报告使用独占创建，不覆盖已有文件。写入超时可能与提交完成同时发生，返回状态会提示检查 workspace。为实现可终止的工具执行，当前版本使用 `fork`，支持 macOS 和 Linux。

## 运行

需要 Python 3.10+ 和仓库根目录的 DeepSeek 配置；真实模型调用需要网络。示例笔记位于 `notes/`，报告写入 `workspace/`。

```bash
cd src/08_agent_runtime
uv sync --extra dev
uv run python -m agent_runtime '整理 Agent Runtime，并保存一份学习卡片。'
```

可用 `--notes` 和 `--workspace` 指定目录。请将要搜索的技术笔记放入 notes 目录。模型根据搜索和阅读结果整理内容；笔记不足、工具故障或达到限制时应检查返回状态。

## 测试与故障实验

```bash
uv run pytest -q
uv run python evals/run_eval.py
```

评测使用临时工作区和可重复的脚本模型，不需要网络。场景包括搜索超时、500 行搜索结果、重复调用和无效决策；报告包含各场景结果，便于检查是否停止重试、上下文是否受控，以及失败状态是否清晰。

指标覆盖所有场景（包括预期失败的实验）：`task_success_rate` 是完成搜索、读取并保存学习卡片的比例；`avg_turns` 和 `avg_tool_calls` 是每个场景的平均模型轮数和工具调用数；`loop_abort_count` 是因重复调用中止的次数；`invalid_schema_count` 是无效决策的次数。这些结果衡量固定脚本的运行边界，不代表真实模型的成功率。
