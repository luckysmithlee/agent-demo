# Skill → MCP → Agent Framework 综合实战

用同一份活动策划 Skill 和同一个 MCP Server，运行「帮我策划一次 100 人分享会」。先查规则、场地和预算，再决定是否申请保存草案，最后核对写入回执。

| 层 | 在这次实战中的职责 |
| --- | --- |
| Skill | 规定何时触发、怎样策划、哪些事实必须核实、何时请人审批。 |
| MCP | 用统一协议发现和调用工具，定义参数、结构化结果和进程角色。 |
| Agent Framework | 驱动工具调用、保留执行状态、暂停和恢复审批、记录运行轨迹。 |

```mermaid
graph LR
  G["活动目标"] --> O["观察输入与 MCP 证据"]
  O --> D["决定下一步或申请审批"]
  D --> A["读工具或获批后保存"]
  A --> V["验证结果和回执"]
  V --> O
  V --> R["交付方案"]
```

## 第一步 · 建立 Skill

查看 [SKILL.md](skills/event-planning/SKILL.md)、[预算](skills/event-planning/references/budget.md)、[场地](skills/event-planning/references/venue.md)和[策划模板](skills/event-planning/templates/plan.md)。宿主复用第 18 课的触发规则，命中时才加载本课的指令。两版用同一份模板呈现工具证据。

## 第二步 · 连接 MCP Server

[服务](src/event_practice/server.py)复用第 7 课的工具包和第 20 课的协会服务。默认 `reader` 只注册读工具。可信宿主通过 `EVENT_MCP_ROLE=organizer` 启动可保存草案的进程，两个框架都在调用写工具前停下来请人确认。

| MCP 工具 | 作用 | 可用角色 |
| --- | --- | --- |
| `search_rules` | 搜索样例规则，返回文档编号和规则文本。 | `reader`、`organizer` |
| `get_room_status` | 查询样例场地的登记状态、容量、设备和费率。 | `reader`、`organizer` |
| `estimate_budget` | 估价，可指定 `room_id` 使用候选场地费率。 | `reader`、`organizer` |
| `create_event_draft` | 接收带时区的开始时间和幂等键，保存内部草案。 | `organizer` |

可用 `uv run python -m event_practice.server` 单独启动默认的 stdio MCP 进程。发布、场地预订和通知均超出本服务的工具范围。样例场地的实际档期需另行确认。草案和幂等记录保存在 MCP 进程内，随进程退出清空。

## 第三步 · 用两个框架运行

从仓库根目录执行。需要 Python 3.10+ 和 `uv`。安装依赖后，课程运行只使用本地数据和固定的工具选择模型，无需 API 密钥。

```bash
cd src/27_skill_mcp_agent_framework
uv run python -m event_practice both "帮我策划一次 100 人分享会" --trace
uv run python -m event_practice both "解释归并排序" --json
uv run python -m event_practice both --save-draft --trace
```

示例使用 A201、2 小时和运行日两周后的北京时间 14:00。自定义活动需显式提供 `--title`、`--attendees`、`--hours`、`--room` 和 `--start-at`。自然语言目标用于 Skill 路由，这些字段由调用方提供。`--json` 输出包括 MCP 证据和回执的报告，`--trace` 将工具或状态节点的轨迹写到标准错误。

运行 `--save-draft` 时，每个框架各展示一次待批准的参数。输入 `yes` 才继续。同一次 `both` 运行若两次都批准，第二次得到相同草案的 `replayed` 回执，便于对照幂等保护。可指定 `--room B105` 观察场地校验阻断，或指定 `--hours 12` 观察预算超限阻断。

框架实现见 [OpenAI Agents SDK](src/event_practice/agents_version.py)和 [LangGraph](src/event_practice/graph_version.py)。[对比报告](COMPARISON.md)记录八个维度及实际运行结果。

## MCP 测试

```bash
uv run --extra dev pytest -q tests/test_event_mcp.py
```

通过 MCP 客户端验证工具发现与调用，覆盖正常参数、缺少参数、非法值、越权、客户端和工具执行超时、空结果、超大结果、并发重复写入及幂等键冲突。

## Skill 触发测试

```bash
uv run python -m event_practice.skill
uv run --extra dev pytest -q tests/test_skill.py
```

固定评测包含 4 个应触发样例和 4 个不应触发样例。正例「帮我策划一次 100 人分享会」命中，负例「解释归并排序」未命中。此次 `TP=4、FP=0、FN=0、TN=4`，precision 和 recall 均为 `1.00`。测试另用容易混淆的表达验证指标会记录误触发和漏触发。样本少且为定向用例，指标仅代表本组样本。

## 双框架联调测试

```bash
uv run --extra dev pytest -q tests/test_frameworks.py
uv run --extra dev pytest -q
```

联调启动真实 stdio MCP 子进程，核对两版证据一致，以及只读、拒绝、批准、场地不足、预算超限路径。批准后比较两版回执，验证同键只生成一份草案。
