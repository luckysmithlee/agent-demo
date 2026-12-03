# 29 单 Agent vs 多 Agent AB Test

用同一批 30 个任务、同一份缓存证据池，对照「一个模型循环完成检索与成文」和「Planner → Researcher → Writer → Verifier」两种架构。统计成功率、引用准确率、延迟、成本、工具调用和人工盲票偏好，最后按预设规则判定是否保留多 Agent 的复杂度。

```text
                      ┌─ Planner（拆 2~3 个子问题）
                      │
问题 → 单 Agent ──────┤
  （检索 ≤4 次）       ├─ Researcher（每个子问题检索 ≤1 次）
                      │
                      ├─ Writer（只用 notes + 证据成文）
                      │
                      └─ Verifier（逐条核对 claim 与证据，必要时让 Writer 修订一次）
```

## 运行

需要 Python 3.10+、`uv`，以及仓库根目录 `.env` 中的 `DEEPSEEK_API_KEY`。先构建证据池（需要能访问 Exa 公开 MCP），再运行实验。

```bash
cd src/29_agent_ab_test
uv sync --extra dev
uv run python evals/build_corpus.py          # 30 个任务，约 1~3 分钟
uv run python -m agent_ab_test --mode live   # 30 任务 × 2 架构
uv run --extra dev pytest -q
```

离线脚本模式不调用模型，用于验证链路和测试：

```bash
uv run python -m agent_ab_test --mode scripted --limit 5
```

脚本模式默认写入 `evals/results_scripted.json` 和 `report_scripted.*`，不会复用 live 模式的 `results.json`；若手动用 `--out` 指向另一种模式的结果文件，程序会在续跑前拒绝。

真实实验默认使用缓存证据池，两条链路拿到完全相同的候选资料，只比较编排差异。想重新构建证据池：

```bash
uv run python evals/build_corpus.py --workers 4
```

## 公平性设计

- 同一模型（DeepSeek `deepseek-flash`）、温度 0、同一任务、同一证据池、同一检索排序。
- 单 Agent 最多检索 4 次；多 Agent 的 Planner 拆 2~3 个子问题，每个 Researcher 最多检索 1 次，总检索次数不超过 4 次。
- 多 Agent 的 Writer 能看到全部证据和 Researcher notes；Verifier 只检查引用支持，不替 Writer 生成内容。
- 失败任务计入成功率和延迟分母；单任务异常不会中断整批实验。
- 两条链路使用相同的最终 JSON 结构和引用编号校验，引用不存在的来源编号会直接判失败。

## 六项指标

| 指标 | 口径 |
| --- | --- |
| 成功率 | 结构有效、引用编号全部可解析、每条必答事实都被证据支持、至少引用一个官方域名来源。 |
| 引用准确率 | 任务级事实支持率：每条必答事实有一条 claim 命中该事实，且 claim 所引证据片段包含该事实的证据关键词。 |
| 引用精确率 | 被证据支持的必答 claim 数 / 命中必答事实的 claim 数；额外 claim 单列，不计入分母。 |
| 延迟 | 单任务墙钟时间，报告均值、P50、P95；包含模型调用和检索。 |
| 成本 | 按 DeepSeek 空闲时段公开价估算：输入缓存未命中 $0.15/M、命中 $0.003/M、输出 $0.60/M；记录实际 token。 |
| 工具调用 | `search_web` 调用次数，含参数无效和检索无结果。 |
| 人工偏好 | 隐藏架构标签的左右盲票；多 Agent 胜率 = 多 Agent 胜场 / 有效决胜场，平局不计入分母。 |

## 判定规则

只有同时满足以下条件才保留多 Agent：

1. 引用准确率相对单 Agent 提升至少 5 个百分点；
2. 成功率不下降；
3. 平均成本不超过单 Agent 的 2 倍；
4. P95 延迟不超过单 Agent 的 2 倍；
5. 人工盲票多 Agent 胜率超过 50%。

人工票未完成时，自动指标达标也只给「待人工确认」，不提前保留；成本或 P95 延迟比无法计算（例如单 Agent 成本为 0）时同样不保留。判定代码在 [verdict.py](src/agent_ab_test/verdict.py)。

## 本次结果

30 个任务、60 行结果，单次运行，温度 0。完整数据见 [report.json](evals/report.json)、[report.md](evals/report.md) 和 [results.json](evals/results.json)。

| 指标 | 单 Agent | 多 Agent | 多 Agent − 单 Agent |
| --- | ---: | ---: | ---: |
| 成功率 | 100.0% | 100.0% | +0.0pp |
| 引用准确率 | 100.0% | 100.0% | +0.0pp |
| 引用精确率 | 97.4% | 96.2% | −1.1pp |
| 平均延迟 | 6.85s | 12.84s | +5.99s |
| P95 延迟 | 8.54s | 15.43s | +6.89s |
| 平均成本 | $0.0010 | $0.0026 | +$0.0016 |
| 平均工具调用 | 2.33 | 2.73 | +0.40 |
| 平均模型调用 | 2.20 | 8.50 | +6.30 |
| 总 token | 154,649 | 420,424 | +265,775 |

- 成本比（多 / 单）：**2.54×**；P95 延迟比：**1.81×**。
- 多 Agent 的 30 个任务中，22 个拆成 3 个子问题，8 个拆成 2 个；Verifier 只在 1 个任务上标记了不受支持的 claim，并触发 1 次 Writer 修订。
- 两条链路都没有伪造引用编号，也没有运行时错误。
- 人工盲票已生成，当前 0 票。

**判定：`drop`。** 引用准确率提升 0pp，未达到 5pp 门槛；成本 2.54×，超过 2× 上限。按「只有确实带来价值才保留复杂度」的规则，本实验不支持保留多 Agent。单 Agent 在这套任务上已经触顶，多 Agent 的拆分和复核没有转化为质量收益，只增加了约 6 次模型调用和 2.5 倍成本。

## 人工盲票

打开 [ballot.html](evals/ballot.html)，左右两侧已隐藏架构标签。按答案正确性、引用可核对性和阅读体验选择更好的一侧，点击「导出投票 CSV」，然后：

```bash
uv run python -m agent_ab_test --tally evals/ballot_votes.csv
```

`ballot.csv` 可直接用表格软件填写；`ballot_key.json` 保存左右侧与架构的对应关系，投票前不要看。`--tally` 只读取投票和密钥，不会重新生成并覆盖 `ballot.csv`。平局不计入胜率分母。

## 文件

| 文件 | 作用 |
| --- | --- |
| `evals/tasks.jsonl` | 30 个任务：问题、官方域名、检索词、必答事实和证据关键词。 |
| `evals/build_corpus.py` | 调用 Exa 构建缓存证据池，并审计官方域名和事实证据是否覆盖。 |
| `evals/corpus.json` | 30 个任务的候选文档，两条链路共用。 |
| `src/agent_ab_test/single_agent.py` | 单 Agent 工具循环。 |
| `src/agent_ab_test/multi_agent.py` | Planner / Researcher / Writer / Verifier 链路。 |
| `src/agent_ab_test/evaluate.py` | 成功率、引用准确率、精确率和伪造引用统计。 |
| `src/agent_ab_test/metrics.py` | 模型调用、工具调用、token、延迟和成本计量。 |
| `src/agent_ab_test/ballot.py` | 盲票 HTML/CSV 生成与投票汇总。 |
| `src/agent_ab_test/verdict.py` | 保留 / 不保留 / 待人工确认的判定规则。 |
| `evals/report.json` / `report.md` | 汇总报告。 |
| `evals/results.json` | 逐任务原始结果，含完整证据，便于复核。 |

## 口径说明

- 自动评分使用关键词和域名代理，不能完全替代人工核对；`claim` 与证据片段的关键词匹配越宽，越可能把“措辞不同但意思正确”判为命中。任务集和关键词见 `tasks.jsonl`，可按需要调整。
- 额外 claim 不参与精确率分母，避免详细回答被误伤；`extra_claims` 仍写入报告供审计。
- 成本按公开价估算，未包含 Exa 检索费用；证据池是一次性构建成本，不计入单任务成本。
- 单次运行、30 个任务，未做多次重复和置信区间；如需更稳的结论，可重复 3 次并取均值。
