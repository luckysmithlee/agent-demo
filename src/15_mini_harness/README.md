# 设计自己的 Mini Harness

把模型决策、工具权限、文件操作和运行状态串成一个离线练习。脚本模型先读取 `input.md`，再申请把摘录写入 `excerpt.md`。下一轮根据工具观察汇报写入结果。

## 运行

需要 Python 3.10+。示例使用标准库和临时工作区，进程退出时清理示例文件。

```bash
cd src/15_mini_harness
PYTHONPATH=src python -m mini_harness
PYTHONPATH=src python -m mini_harness --approve
```

第一条命令记录审批拒绝，第二条命令允许新建文件。两条命令都打印 `result` 和 `trace`。`completed` 表示模型给出了最终答复，写入是否成功可看 `write_file` 的 `tool_result` 事件。Trace 用 `run_id` 串联，记录轮次、工具名和状态。

如需保留结果，可准备一个含 `input.md` 的目录，再运行 `PYTHONPATH=src python -m mini_harness --workspace /path/to/workspace --approve`。已有的 `excerpt.md` 会保留，运行会反馈文件已存在。

## 循环与模块

一次 `await harness.run(task)` 先创建状态。每轮检查剩余轮次和上下文预算，调用 `await model.decide(context=..., tools=...)`，应用 `ToolCall` 或 `FinalAnswer`，再保存状态。工具结果回到下一轮上下文，收到最终答复或达到限制时返回。

| 模块 | 职责 |
| --- | --- |
| `runtime.py` | 驱动异步决策循环，每轮处理一次工具调用或最终答复。 |
| `state.py` | 保存进程内状态快照，可用 `await store.load(run_id)` 检查轮次和观察。 |
| `context.py` | 按 JSON 序列化后的字符数计预算，保留任务和最近观察。最新观察的正文放不下时标记 `omitted`。 |
| `tools.py` | 提供工具 schema，验证工具名和参数，调用 `read_file` 或 `write_file`。 |
| `approvals.py` | 默认拒绝写入。可注入异步审批回调，只有返回 `True` 才允许当前请求。 |
| `workspace.py` | 解析并验证相对路径，读取 UTF-8 普通文件或独占新建文件。每个文件上限为 16 KiB。 |
| `trace.py` | 记录启动、审批、工具结果和结束事件。 |

### 工作区路径边界

`Workspace.safe_path(relative)` 解析相对路径及符号链接，再检查解析后的目标是否仍在根目录内。`read_file(path)` 经该检查后读取 UTF-8 文件。绝对路径与指向外部的链接会被拒绝，写入要求父目录已经存在。

这里的保护范围是路径边界。工作区及其上级目录须由可信调用方管理，路径检查和文件打开之间存在时间差。若要运行不可信代码或与不可信进程共享工作区，需要操作系统层面的隔离。

## 测试

```bash
uv sync --extra dev
uv run pytest -q
```
