# 16 文件研究 Agent

用 20 份模拟 Markdown 技术资料研究知识库增量索引的上线与回滚。材料包含现行规范、历史方案和相邻主题。Agent 需要找到现行证据，并用文件名和行号支撑报告。

## 运行与评测

需要 Python 3.10+ 和 macOS 或 Linux。从仓库根目录进入实战目录。离线评测只使用标准库，由脚本模型根据搜索结果读取片段并写报告。

```bash
cd src/16_file_research_agent
PYTHONPATH=src python evals/run_eval.py
```

用同一问题和评分标准评测真实模型。模型配置读取仓库根目录的 `.env`，研究问题和工具返回的证据会发给配置的模型服务。

```bash
uv sync --extra live --extra dev
uv run python evals/run_eval.py --live
uv run pytest -q
```

两种评测都会打印产物目录和结果。可用 `--output RUN_DIR` 指定本次运行的新目录。也可以直接研究自己的资料和问题。

```bash
uv run python -m file_research_agent \
  --corpus data/corpus --output /tmp/file-research-custom \
  '为 Markdown 知识库的增量索引写一份上线和回滚摘要。'
```

## 工具与产物

| 步骤 | 工具 | 读写范围 |
| --- | --- | --- |
| 1 | `list_files` | 列出资料目录顶层的 Markdown 文件名。 |
| 2 | `search_files` | 首次搜索在本地扫描资料，向模型返回最多 8 个文件名与命中行。 |
| 3 | `read_section` | 读取已定位命中附近的闭区间，每次最多 16 行、2,400 个字符。 |
| 4 | `write_notes` | 写入或更新 `notes.md`，记录证据和待查事项。 |
| 5 | `write_report` | 将带引用的报告写入 `report.md`，成功后结束研究。 |

运行循环最多调用模型 20 次，每轮最多执行一次工具。工具结果带有剩余轮次，指导模型为笔记和报告保留两轮。文档正文通过步骤 3 逐段进入上下文。达到轮次上限或模型调用失败时，`metrics.json` 会记录状态，已生成的笔记和日志可用于复盘。每次本地搜索扫描和每次区段读取都写入 `read_log.jsonl`，包含模型轮次、文件、行范围和字符数。

## 验收指标

| 指标 | 计算方式 |
| --- | --- |
| 报告正确度 | 逐项核对 8 条预期事实。结论需要在同一项引用对应文件和行，且引用范围须实际读过。 |
| 读取文件数 | 正文进入模型上下文的不同 Markdown 文件数。 |
| 读取字符数 | 正文片段的 Unicode 字符总数，含换行。重复区段按每次读取累计。 |
| 总 token | 累加模型服务每轮返回的 `usage.total_tokens`，含输入和输出。离线或任一轮缺用量时为 `null`。 |
| 运行时间 | 从创建运行目录到模型停止并汇总读取指标的耗时，包含模型请求。 |

首次搜索对本地资料的扫描文件数和字符数也会汇总到 `metrics.json`。固定案例要求 8 条事实全部正确，正文读取文件数最多 8 个，读取字符数低于文集的 35%，且模型轮次在 1 至 20 之间。真实模型评测同时要求取得总 token 用量。
