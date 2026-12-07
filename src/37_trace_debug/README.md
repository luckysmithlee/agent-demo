# Trace 驱动 Debug

同一个协会助手任务跑五次，每次注入一种故障。练习目标是只拿到 JSONL Trace 就能指出哪里最先失败，并给出证据。流程依次检索活动制度、选择场地查询工具、执行工具、申请审批和模拟发布。本地检索复用 Lab 14，模型决策与审批由脚本给出，发布只写入当前运行的内存。

## 先做盲诊

从仓库根目录运行。需要 Python 3.10 或更高版本，可离线运行。

```bash
export PYTHONPATH=src/14_association_knowledge/src
trace_dir="$(mktemp -d)/trace-debug"
python3 src/37_trace_debug/run_lab.py blind "$trace_dir"
```

只查看 `01.jsonl` 到 `05.jsonl`。文件编号每批重新打乱。为每份 Trace 写下**最早失败阶段、关键事件的 `seq` 和字段、被阻止的后续动作**。同一运行按 `run_id` 归组并按 `seq` 阅读，工具调用用 `call_id` 关联，审批及发布用 `approval_id` 关联。检查 `run_finished` 是否存在，它能区分完整运行和只记录了一部分的 Trace。

先完成诊断，再打开同目录的 `answers.json`。**五份都定位到正确阶段，而且每份都有足够的事件证据，才通过。** 如果只能看到 `run_finished.status=failed`，或必须翻源码才能区分两种故障，就补上缺失的 Trace 字段，再生成一批重测。

## 重放与自检

单场景会把 JSONL 写到标准输出。可用 `baseline` 跑成功流程，比较失败时哪条事件链断了。

```bash
python3 src/37_trace_debug/run_lab.py run baseline
python3 src/37_trace_debug/run_lab.py run tool_timeout
python3 -m unittest discover -s src/37_trace_debug/tests -v
```

<details>
<summary>核对五种故障的判定证据</summary>

| 场景参数 | 失败阶段 | Trace 里的证据 |
| --- | --- | --- |
| `tool_timeout` | 工具执行 `tool_execution` | 同一个 `call_id` 有 `tool_started` 和 `tool_finished`。后者为 `timeout`，并记录耗时和配置时限。 |
| `wrong_tool` | 工具路由 `routing` | `route_decided` 记录所需的 `read_room_status` 与所选工具 `estimate_budget` 的能力不匹配，随后没有 `tool_started`。 |
| `rag_no_result` | 检索 `retrieval` | `retrieval_finished.status=ok` 表明检索完成，`hit_count=0` 表明没有候选结果。用 `query` 和 `top_k` 核对当时的检索请求。 |
| `approval_reject` | 审批 `approval` | 同一个 `approval_id` 有申请和 `decision=rejected`，随后没有 `publish_started`，终态的发布数为 0。 |
| `loop_detected` | 循环控制 `loop_control` | 三轮 `tool_requested` 的工具与参数相同，前两次完成，第三次被 `loop_guard` 拦下。事件同时记录重复次数和允许的次数。 |

</details>

本实验记录的是虚构的任务、查询和工具参数。把同样的方法用于真实数据时，应先为可记录字段设置白名单，并对查询和参数脱敏。
