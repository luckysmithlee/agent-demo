"""运行事件的类型常量。

事件日志是运行面板的唯一事实来源：工作线程只负责追加事件，服务端快照和
前端界面都用同一套归约规则把事件折叠成状态。页面刷新后从头重放事件即可恢复现场。
"""

# 运行生命周期
RUN_STARTED = "run_started"
CANCEL_REQUESTED = "cancel_requested"
RUN_COMPLETED = "run_completed"
RUN_CANCELLED = "run_cancelled"
RUN_FAILED = "run_failed"

# 计划与待办
PLAN_UPDATED = "plan_updated"
TODO_UPDATED = "todo_updated"

# 助手消息，按分块流式输出
MESSAGE_START = "message_start"
MESSAGE_DELTA = "message_delta"
MESSAGE_END = "message_end"

# 工具调用，输出按分块流式输出
TOOL_CALL_START = "tool_call_start"
TOOL_CALL_DELTA = "tool_call_delta"
TOOL_CALL_END = "tool_call_end"

# 人工审批：请求、决定
APPROVAL_REQUESTED = "approval_requested"
APPROVAL_RESOLVED = "approval_resolved"

# 产物与成本
ARTIFACT_CREATED = "artifact_created"
COST_UPDATED = "cost_updated"
