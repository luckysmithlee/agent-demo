# Agent 运行面板

把 Agent 的一次运行做成可以观察和干预的控制台：左栏显示当前任务、Plan 和 Todo，中栏是流式的助手输出，右栏是实时的 Tool Timeline、Artifacts 和 Cost，底部提供 Cancel、Approve、Reject 和 Edit Action。只用 Python 标准库：`http.server` 提供接口，SSE 推送事件，工作线程执行脚本化任务。

## 运行

需要 Python 3.10+，没有第三方依赖。

```bash
cd src/31_agent_run_panel
PYTHONPATH=src python -m agent_run_panel
```

打开 http://127.0.0.1:8765，输入任务后点「开始」。脚本化的 Agent 会依次列出目录、读取报名表、运行统计脚本、写入报告，其中 `run_python` 和 `write_file` 属于危险工具，执行前会停在审批门上等待决定。

| 操作 | 效果 |
| --- | --- |
| Approve | 按原参数执行工具 |
| Reject | 工具标记为已拒绝，Agent 跳过这一步继续运行 |
| Edit Action | 展开参数编辑器，修改 JSON 后批准，工作线程按修改后的参数执行 |
| Cancel | 请求取消，工作线程在最近的检查点退出 |
| 刷新页面 | 新的 SSE 连接从头重放事件，界面恢复到刷新前的状态 |

可选参数：`--port 9000` 换端口，`--speed 0.3` 把所有延迟乘以 0.3 让运行更快，`--open` 启动后打开浏览器。

## 验收对照

| 验收项 | 实现 | 测试 |
| --- | --- | --- |
| Tool Call 实时显示 | 工具输出按分块发出 `tool_call_delta`，SSE 连接在有新事件时被条件变量唤醒并推送 | `test_sse_streams_events_in_real_time` |
| 审批能真正暂停 | 危险工具前工作线程阻塞在 `ApprovalGate.wait()`，阻塞期间没有任何新事件 | `test_approval_pauses_worker_until_resolved` |
| 刷新页面不丢 run | 运行状态保存在服务端；新连接从头重放事件，快照与重放结果一致 | `test_fresh_connection_replays_full_log`、`test_snapshot_equals_replay` |
| Cancel 后 worker 停止 | 置位取消标志并唤醒审批门，工作线程在检查点退出并发出 `run_cancelled`，之后不再有事件 | `test_cancel_stops_worker_and_releases_slot`、`test_cancel_while_waiting_approval` |
| Completed 后 artifact 可下载 | `write_file` 被批准后登记产物，`/artifacts/<name>` 以附件形式返回 | `test_artifact_download_after_completion` |

## 事件日志是唯一事实来源

工作线程只做一件事：往事件日志追加事件。`RunState.apply` 把事件按顺序归约成快照，前端 `app.js` 里的 `reduce` 是同一套规则的 JavaScript 版本。两边一致，所以刷新页面不需要额外的恢复逻辑：浏览器建立新的 `EventSource`，服务端从 id 1 开始重放，界面重演一遍就回到了原状。

事件 id 从 1 连续递增，所以 `events[last_id:]` 恰好是缺失的部分。`EventSource` 断线自动重连时会带上 `Last-Event-ID`，服务端据此只补发缺失事件，不会把同一段流式文本拼接两次。

```
浏览器                PanelServer                 RunStore                AgentWorker
  │  EventSource ──────► stream_events ──┐          │                        │
  │  POST /approval ────► resolve_approval│ emit → 追加事件、归约、notify_all │
  │  POST /cancel ──────► cancel ─────────┘          │◄──── tool_call_delta ──┤
  │  GET /artifacts/x ───► serve_artifact             │◄──── approval_requested┤
  │                                          cond.wait 唤醒 SSE 线程推送       │ gate.wait() 阻塞
```

### 审批门

`ApprovalGate` 是一次性的闸门。工作线程在危险工具前调用 `open_approval` 登记闸门并发出 `approval_requested`，然后阻塞在 `wait()` 上。控制面的 `resolve_approval` 在锁内先发出 `approval_resolved`，再放行闸门，这样决定事件一定排在后续工具事件之前。Edit Action 提交的参数随 `approval_resolved` 一起记录，时间线展示的是最终执行的参数，并带「已编辑」标记；修改后的参数仍要经过工具校验，不安全的路径会让工具以 `error` 结束。

### 协作式取消

Python 线程不能被强制终止。取消的做法是置位 `cancel_event`：工作线程在每个分块前调用 `checkpoint`，所有延迟都用 `cancel_event.wait` 代替 `time.sleep`，所以取消请求会立刻打断睡眠；阻塞在审批门上的线程会被 `wake()` 唤醒并得到 `RunCancelled`。`cancel_requested` 由 HTTP 线程发出，状态变为 `cancelling`；`run_cancelled` 由工作线程自己在退出前发出，收到它就说明线程已经停止。停止的延迟上限是一个分块间隔（0.25 秒乘以 `--speed`）。

## 模块

| 模块 | 职责 |
| --- | --- |
| `events.py` | 事件类型常量。 |
| `state.py` | `RunState.apply` 把事件归约成快照；费用估算。 |
| `approvals.py` | `ApprovalGate`、`Decision` 和 `RunCancelled`。 |
| `tools.py` | 脚本化工具：按参数生成分块输出，区分安全与危险工具，校验参数。 |
| `agent.py` | `AgentWorker` 线程和 `RunContext` 发射器；`run_script` 是模拟的决策序列。 |
| `store.py` | `RunStore` 保存事件日志、快照、审批门、工作线程和产物，所有读写持锁。 |
| `server.py` | 路由、SSE 推送、产物下载和运行控制接口。 |
| `static/` | 单页面前端：`index.html`、`app.css`、`app.js`，没有构建步骤。 |

## 接口

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/runs/current` | 最近一次运行的 id 和状态，页面加载时据此连接事件流。 |
| `GET /api/runs/<id>/events` | SSE 事件流；请求头 `Last-Event-ID` 之后的事件先补发，再持续推送。 |
| `GET /api/runs/<id>` | 当前快照。 |
| `POST /api/runs` | `{"task": "..."}`，创建并启动运行；已有活动运行时返回 409。 |
| `POST /api/runs/<id>/cancel` | 请求取消；运行已结束时返回 409。 |
| `POST /api/runs/<id>/approval` | `{"tool_call_id": "tc-3", "decision": "approve" | "reject", "args": {...}}`；`tool_call_id` 必填并绑定当前审批，`args` 可选，用于 Edit Action。 |
| `GET /api/runs/<id>/artifacts/<name>` | 下载产物。 |

## 测试

```bash
uv sync --no-editable --extra dev
uv run --no-editable pytest -q
```

`--no-editable` 绕开 uv 0.11 加 setuptools 可编辑安装的 `EEXIST` 构建错误；测试通过 pytest 配置里的 `pythonpath = ["src"]` 直接引用源码，不依赖安装方式。不想创建虚拟环境时可以用一条命令：`uv run --no-project --with pytest python -m pytest -q`。

store 级用例直接驱动 `RunStore`，HTTP 级用例在随机端口启动 `PanelServer`，用后台线程读取 SSE 流。

## 边界与取舍

- 运行状态只在内存里：刷新页面不丢，但服务端重启会丢。要跨进程恢复，需要把事件日志落盘，并在重启后把中断的运行标记为失败；可以参考 [实战 22](../22_langgraph/README.md) 的检查点思路。
- 同一时刻只允许一个活动运行。前端的 Plan、Todo 和消息是脚本化 Agent 的输出，接真实模型时把 `run_script` 换成决策循环即可，事件协议不变。
- token 数和费用是模拟值，只用来演示 Cost 面板的实时更新。
- 服务只监听 127.0.0.1 且没有鉴权，不要暴露到不可信网络。
- pytest 只覆盖服务端，`app.js` 的渲染逻辑没有自动化测试。改动渲染代码后要在浏览器里走一遍完整流程：三次审批、下载产物、刷新页面、取消，确认底部操作栏在各状态下都正确启用和禁用。
