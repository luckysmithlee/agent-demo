# 32 本册综合实战 · 两 Agent 协作与 Approval UI

Research Agent 检索证据并交付事实、来源和不确定性。Coordinator Agent 接收目标，决定何时调用 Research，生成最终方案，并在写入前申请人工审批。

## 运行两个任务

在本章目录执行以下命令。在浏览器打开 [本地协作台](http://127.0.0.1:8766/)。界面使用 Python 3.10+ 标准库和内置证据，启动时会打印产物目录。需要指定目录时，传入 `--workspace` 和一个已有的目录。

```bash
cd src/32_two_agent_capstone
PYTHONPATH=src python -m two_agent_capstone serve
```

| 任务 | 协作方式 | 操作与观察 |
| --- | --- | --- |
| 给协会新人设计 Git 入门工作坊，练习创建分支与定位合并冲突 | **Agent-as-Tool** | 启动后观察 Coordinator 调用 Research。研究结果作为一次工具返回，Coordinator 全程持有会话，生成带引用的课程安排并发起审批。 |
| 排查协会 Python 项目依赖不一致，制定依赖锁定与 CI 复现方案 | **Handoff** | 启动后 Research 接管会话，可以直接追问 `CI 怎样用 uv sync --locked 检查锁文件？`。点击「交还给 Coordinator Agent」后，Coordinator 用累计的研究产物生成方案并发起审批。 |

审批卡展示**动作、对象、参数、影响、是否可撤销**。先核对路径和完整内容。批准后只新建当前提案中的 Markdown 文件，已存在的文件会受到保护。拒绝后仍可查看方案。撤销这次新建可删除生成的文件。过期或重复提交的审批无法再次写入。

## 路由、校验和审批

```mermaid
graph TD
    T["Task"] --> R["Router"]
    R -->|简单抽取| S["Fast Model"]
    R -->|普通 Tool Agent| G["General Model"]
    R -->|复杂推理| H["Reasoning Model"]
    H --> V["Verifier"]
    S --> P["方案"]
    G --> P
    V --> P
    P -->|请求写入| A["Approval UI"]
    A -->|批准| W["写入方案"]
    A -->|拒绝| X["结束审批"]
```

图里的 Router 与 Verifier 是路由和校验步骤。实战用任务的 `needs_research` 标记区分直接抽取和委派研究，用 Handoff 演示复杂任务的多轮研究。代码校验产物结构、来源引用及最终方案步骤。真实评测给两组使用同一个模型，便于观察编排本身的差异。

## A2A 思维实验

假设 Research 是另一个团队部署的服务。Coordinator 按能力名 `research.evidence.v1` 发起 JSON 任务，传入唯一请求 `task_id`、资料主题 `case_id`、目标 `goal` 和可选的 `question`。回执用 `task_id` 关联请求，`artifact` 放研究产物。产物顶层字段固定如下。

```json
{
  "status": "success",
  "facts": [{"claim": "git switch -c 创建并切换到新分支。", "source_ids": ["S1"]}],
  "sources": [{"id": "S1", "title": "Git · git-switch", "url": "https://git-scm.com/docs/git-switch"}],
  "uncertainties": []
}
```

`facts` 的项目带 `claim` 和 `source_ids`，`sources` 的项目带 `id`、`title` 和 `url`。同一个 `case_id` 的来源编号在追问前后须指向相同的来源。`success` 要求至少一条有来源的事实。资料不足时返回 `insufficient_evidence`，事实和来源留空，在 `uncertainties` 说明缺什么。

把本地 Research 替换为 [测试里的黑盒实现](tests/test_workflow.py)，Coordinator 照常识别能力、提交 Task Contract、读取 Status 和 Artifact。Prompt、Memory、Tools 和 Framework 都在服务内部。本章用进程内 JSON 模拟这层边界，跨进程 A2A 协议可继续参照 [实战 30](../30_a2a_contest_intel_network/README.md)。

## 20 题配对 A/B

每题两组共用目标、证据池和评分标准，交替先跑单组、双组。单 Agent 一次整理证据与方案。双 Agent 在 17 道需要研究的题上使用 Agent-as-Tool，由 Research 研究、Coordinator 生成方案。其余 3 道简单抽取两组都直接完成。两条路径测到方案生成，交互式审批和人工等待用时留在上面的浏览器练习里。

```bash
PYTHONPATH=src python -m two_agent_capstone benchmark
PYTHONPATH=src python -m two_agent_capstone benchmark --details > ab-results.json
```

默认模式使用脚本替身，方便核对 40 次运行是否完整、工具如何计数和评分如何工作。真实模式使用仓库根目录 `.env` 的模型配置。下例给出本次实验采用的每百万 token 美元单价，依次为输入缓存未命中、输出、输入缓存命中。请按所选模型和时段填写单价。

```bash
uv run --extra live python -m two_agent_capstone benchmark --live 0.15 0.60 0.003 --details
uv run --extra dev python -m pytest -q
```

| 指标 | 口径 |
| --- | --- |
| `success_rate` | 方案结构有效，来源可核对，且每条必答事实均匹配指定证据的任务占比。 |
| `cost` | 每题平均美元估算，用服务返回的 token 计量。脚本为零，缺计量则显示 `null`。 |
| `latency` | 每题平均墙钟毫秒，含工具、编排和模型调用。 |
| `citation_accuracy` | 每题的必答事实支持率取平均，要求关键词命中且引用指向指定证据。独立事实可以分开陈述。 |
| `tool_calls` | 每题平均工具调用数，计入证据检索以及 Coordinator 对 Research 的工具调用。 |

### 本次真实模型结果

同一批 20 题在 DeepSeek `deepseek-flash` 各运行一遍，共 40 次。检查原始输出时发现，SQLite WAL 与 JSON Lines 的独立事实会被拆开陈述，Git 停止追踪的题也应核对保留本地文件。修订评分条目后，用两组原始输出统一重新评分。

| 指标 | 单 Agent | 双 Agent | 双组 − 单组 |
| --- | ---: | ---: | ---: |
| `success_rate` | 100% | 100% | 0 个百分点 |
| `cost` | $0.000171 | $0.000207 | +$0.000036 |
| `latency` | 1,416 ms | 1,850 ms | +433 ms |
| `citation_accuracy` | 100% | 100% | 0 个百分点 |
| `tool_calls` | 1.00 | 1.85 | +0.85 |

本批任务的质量持平，双 Agent 平均耗时和预估费用更高。关键词评分只检核必答事实与指定证据，复杂任务、开放检索和重复运行仍需另行测量。
