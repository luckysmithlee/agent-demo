# 28 Research + Writer

Research Agent 检索资料，把已确认的事实、来源和仍待核实的问题交给 Writer Agent。Writer 只接收这份 JSON，按其中的事实和来源成文。搜索能力只在 Research 阶段可用。

```text
研究问题 → Research Agent → 研究 JSON → Writer Agent → 文章 JSON
```

```json
{
  "facts": [],
  "sources": [],
  "uncertainties": []
}
```

`facts` 的每一项含 `id`、`text` 和 `source_ids`。`sources` 的每一项含 `id`、`title` 和 `url`。`uncertainties` 保存仍待核实的问题。Research 检索一次，程序根据检索结果填入来源，并为事实编号。资料不足时，Research 会记录待核实事项。

Writer 的输出含标题 `title`、正文 `paragraphs` 和 `uncertainties`。正文每段含 `text` 和 `fact_ids`。运行时校验引用是否存在、正文是否覆盖报告中的全部事实编号、待核实事项是否保留。编号检查验证引用关系，正文措辞是否忠于证据仍需按内容核对。

## 运行

需要 Python 3.10+ 和 `uv`。从仓库根目录进入实战目录。离线示例使用固定的虚构协会资料，主题为「协会 Git 入门工作坊」。命令会输出包含 `research` 和 `article` 的 JSON。

```bash
cd src/28_research_writer_agents
uv run python -m research_writer_agents
```

联网运行前，在仓库根目录的 `.env` 配置 `DEEPSEEK_API_KEY`。Research 复用 Lab 05 的 Exa 公开 MCP 检索。研究问题和检索片段会发送给研究阶段的模型服务，写作阶段的模型请求携带固定提示词和研究 JSON。 [Lab 05](../05_technical_research/README.md)

```bash
uv run python -m research_writer_agents "Python asyncio TaskGroup 如何传播异常" --live
```

## 分阶段评测

```bash
uv run python evals/run_eval.py
uv run --extra dev pytest -q
```

| 阶段 | 评测输入 | 检查项 |
| --- | --- | --- |
| Research | 青禾编织开放日问题和固定检索资料 | 是否提取地点和人数上限并分别引用对应来源，是否排除无关来源，是否标明报名截止时间待核实。 |
| Writer | 事先写好的研究 JSON | 输入是否只含约定的交接内容，标题和正文是否完整，事实是否覆盖并正确引用，待核实事项是否保留，正文是否加入样例中可识别的新信息。 |

评测报告分别列出 `research` 和 `writer` 的检查项与输出。Writer 使用相同的研究输入，Research 的漏项不会传到这项评测。默认使用脚本模型复现固定场景。加 `--live` 可在相同检索资料和评分规则下分别评测真实模型，需要 `DEEPSEEK_API_KEY`。

评分规则覆盖固定场景。人工复核文章时，可以看标题是否准确概括正文、读者能否快速找到参与条件，以及改写是否改变了事实或确定程度。

```bash
uv run python evals/run_eval.py --live
```
