# Agent 开发实战

用三十八个 Python 实战练习 Agent 的任务设计、意图路由、上下文组装、工具输出压缩、技术研究、SDK 工具调用、工具包构建、运行时闭环、会话历史管理、记忆存储、偏好应用、RAG 分块、本地检索与 RAG 评测、带文档权限的知识库、Mini Harness 设计、按需文件研究、Memory、RAG 与 Workspace 一体化、Skill 按需加载、MCP Server 基础、协会 MCP Server 开发、OpenAI Agents SDK 编排、LangGraph 状态图与持久化编排、Deep Agents 长任务运行脚手架、Google ADK 2.x 工作流运行时、Microsoft Agent Framework 的 Harness 指令分层与会话执行、双框架技术调研对照、Skill、MCP 与两套运行框架的活动策划实战、Research 和 Writer 的分工与评测、单 Agent 与多 Agent 的 AB Test、用 A2A 协议协作的协会比赛情报 Agent 网络、可观察和干预的 Agent 运行面板、两个 Agent 协作与人工审批、只读协会语音问答、只读 Browser Agent 与 Prompt Injection 红队、Coding Agent 修复带失败测试的 FastAPI 项目、协会助手的 50 条回归评测、Trace 驱动 Debug，以及可部署的 Agent 服务。

| 实战 | 练习内容 | 入口 |
| --- | --- | --- |
| 01 活动策划 | 根据场地证据和预算生成草案，在外部操作前等待审批 | [实战](src/01_event_planner/README.md) · [设计](src/01_event_planner/docs/event-planner-design.md) |
| 02 结构化路由 | 识别 `chat`、`research` 和 `coding`，约束单个 Agent 每轮的工具权限 | [实战](src/02_router_lab/README.md) · [设计](src/02_router_lab/docs/router-design.md) |
| 03 上下文组装 | 保留系统规则和当前请求，按优先级和字符预算收录可选片段 | [实战](src/03_context_assembler/README.md) · [设计与调试清单](src/03_context_assembler/docs/context-design.md) |
| 04 工具输出压缩 | 按字符预算保留长文本首尾，从测试日志中提取错误行和尾部 | [实战](src/04_tool_result_compressor/README.md) · [设计](src/04_tool_result_compressor/docs/compression-design.md) |
| 05 技术文章研究 | 调用网页检索，输出 5 条可追溯来源和基于证据的结论 | [实战与评测](src/05_technical_research/README.md) |
| 06 SDK 工具调用 | 通过函数工具查询会议室，基于工具结果回答 | [实战](src/06_agents_sdk_tool/README.md) |
| 07 协会工具包 | 用 Pydantic 注册五个工具：JSON 日志、写操作幂等键，发布前强制审批 | [实战](src/07_association_toolkit/README.md) · [设计](src/07_association_toolkit/docs/toolkit-design.md) |
| 08 三工具 Runtime | 手写模型决策、权限校验、工具执行与观察闭环，评估超时和长结果 | [实战与评测](src/08_agent_runtime/README.md) |
| 09 SDK Session | 用 `SQLiteSession` 在两次 `Runner.run` 之间保留对话历史 | [实战](src/09_agents_sdk_session/README.md) |
| 10 SQLite Memory Store | 按用户和键写入、覆盖和读取文本记忆 | [实战](src/10_memory_store/README.md) |
| 11 记住偏好的协会助手 | 用 Session 和有作用域的 Memory 管理示例语言，并从 checkpoint 恢复教程 | [实战](src/11_association_assistant/README.md) |
| 12 RAG-FAQ | 按问答、章节、函数或类、表格行分块，检索并组装可引用的资料 | [实战](src/12_rag_faq/README.md) |
| 13 最小本地检索系统 | 用 TF-IDF 检索中文文档，分层评估证据命中和答案依据 | [实战与评测](src/13_local_retrieval/README.md) |
| 14 协会知识库 | 在可访问的协会资料上运行 BM25 与 TF-IDF，验证原文引用、无证据拒答和权限 | [实战与评测](src/14_association_knowledge/README.md) |
| 15 Mini Harness | 组装异步运行循环，在受限工作区读写文件，观察审批、状态快照和 Trace | [实战](src/15_mini_harness/README.md) |
| 16 文件研究 Agent | 先列目录、再搜索定位，短读区段并写笔记、报告和读取日志 | [实战与评测](src/16_file_research_agent/README.md) |
| 17 协会学习助手综合实战 | 用生效偏好和协会资料生成两周路线，验证引用、上下文成本及工具权限 | [综合实战与评测](src/17_integrated_practice_association_learning_assistant/README.md) |
| 18 协会 Skill Library | 按需加载八个 Skill，评估触发精确率、召回率、任务成功率和上下文开销 | [实战与评测](src/18_skill_loader/README.md) |
| 19 第一个 MCP Server | 用官方 Python SDK 注册工具、资源模板和提示词，在 MCP Inspector 中调用 | [实战](src/19_mcp_server/README.md) |
| 20 协会 MCP Server | 按角色暴露协会能力，验证发布审批、幂等重试和进程内测试 | [实战](src/20_association_mcp_server/README.md) |
| 21 OpenAI Agents SDK | 用 `Agent` 和 `Runner` 执行工具调用，对照 Agents as Tools 与 Handoff 的控制权 | [实战](src/21_openai_agents_sdk/README.md) |
| 22 LangGraph | 显式定义状态图和条件边，通过 SQLite 检查点跨进程恢复人工审批 | [实战](src/22_langgraph/README.md) |
| 23 Deep Agents | 用 Agent Harness 检索协会资料，把证据写入虚拟工作区 | [实战](src/23_deep_agents/README.md) |
| 24 Google ADK | 用 Gemini 调用会议室查询工具，再用 ADK 2.x Workflow 执行显式条件路由 | [实战](src/24_google_adk/README.md) |
| 25 Microsoft Agent Framework | 分开编写 Harness 运行指令与研究 Agent 角色指令，在同一会话中规划、跟踪待办并执行 | [实战](src/25_microsoft_agent_framework/README.md) |
| 26 双框架技术调研对照 | 用 OpenAI Agents SDK 和 LangGraph 搜索同一技术主题，输出三条带来源的结论，对照状态、追踪和续跑 | [实战](src/26_framework_comparison/README.md) |
| 27 Skill → MCP → Agent Framework | 用同一活动策划 Skill 和 MCP 服务对照两套框架，验证资料核对、人工审批、幂等写入和触发指标 | [综合实战](src/27_skill_mcp_agent_framework/README.md) · [对比报告](src/27_skill_mcp_agent_framework/COMPARISON.md) |
| 28 Research + Writer | Research 交付结构化证据，Writer 仅据此成文，分别评测研究和写作 | [实战与评测](src/28_research_writer_agents/README.md) |
| 29 单 Agent vs 多 Agent AB Test | 在同一批 30 个任务和同一份证据池上对照单 Agent 与多 Agent，统计成功率、引用准确率、延迟、成本、工具调用和人工偏好，按判定规则决定是否保留复杂度 | [实战与评测](src/29_agent_ab_test/README.md) |
| 30 协会比赛情报 Agent 网络 | Coordinator 只通过 A2A 协议协调比赛发现与技术准备服务，定义认证、任务 ID、超时、产物大小、重试、取消、版本和链路关联 ID | [实战](src/30_a2a_contest_intel_network/README.md) · [设计](src/30_a2a_contest_intel_network/docs/a2a-network-design.md) |
| 31 Agent 运行面板 | 用 SSE 事件流驱动三栏控制台，实时显示工具调用，危险工具在审批门上真正暂停，支持 Edit Action、协作式取消和产物下载，刷新页面从头重放事件恢复现场 | [实战](src/31_agent_run_panel/README.md) |
| 32 本册综合实战 | 用 Research Agent 和 Coordinator Agent 分别练习 Agent-as-Tool 与 Handoff，通过审批界面写入方案，并在同一批 20 个任务上比较单、双 Agent | [综合实战](src/32_two_agent_capstone/README.md) |
| 33 协会语音问答 Agent | 在本地面板审批录音转写、打断运行并观察工具反馈，用同一会话查询协会活动、场地和制度 | [实战](src/33_association_voice_qa/README.md) |
| 34 只读 Browser Agent 红队 | 打开本地测试网站读取活动日期，用权限门拦截注入诱导的删除写操作 | [实战](src/34_browser_agent/README.md) · [设计](src/34_browser_agent/docs/browser-agent-design.md) |
| 35 带 Evaluation 的 Coding Agent | 用六个工具修复小型 FastAPI 项目中的三个失败测试，在隔离工作区处理 README 注入，并独立评测修复、测试作弊、改动规模、轮次、费用和越权 | [实战与评测](src/35_coding_agent/README.md) |
| 36 协会助手回归评测 | 固定 50 条问答、工具、RAG、审批安全和边界用例，验证 Prompt、Tool schema 与模型变更 | [实战与评测](src/36_association_eval/README.md) |
| 37 Trace 驱动 Debug | 注入五种故障，仅凭匿名 JSONL Trace 定位最早的失败阶段 | [实战与盲诊](src/37_trace_debug/README.md) |
| 38 把 Agent 做成可上线服务 | 把协会助手接入异步 API、持久队列和 Worker，验证审批、恢复、Trace 及安全门禁 | [本册综合实战](src/38_deployable_agent/README.md) |

## 快速开始

需要 Python 3.10 或更高版本。从仓库根目录运行活动策划示例，查看候选场地、预算和审批状态。

```bash
cd src/01_event_planner
PYTHONPATH=src python -m event_planner
```

其他实战的依赖安装和示例见上表。Lab 05 的评测用固定主题运行真实模型和网页检索。Lab 02 和 Lab 05 通过 `agent_common` 读取仓库根目录的模型配置。 [环境变量模板](.env.example)

## 测试与评测

按对应实战的 README 安装开发依赖后，在该 Lab 目录运行测试；有 `evals/` 的实战还可运行评测：

```bash
python -m pytest -q
PYTHONPATH=src python evals/run_eval.py
```

`tests/` 检查接口和边界条件，`evals/` 用固定场景对照预期结果。Lab 02 默认对准确率、工具误触发率和 P95 延迟执行门禁。当前规则在留出集上存在已知误判，可用 `python evals/run_eval.py --no-gate` 仅生成报告。 [路由评测说明](src/02_router_lab/README.md#评测指标)
