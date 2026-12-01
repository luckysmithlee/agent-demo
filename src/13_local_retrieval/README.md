# 13 最小本地检索系统

用三条协会规则练习本地检索。安装依赖后，示例可离线运行，索引保存在内存里。

```bash
cd src/13_local_retrieval
python -m pip install -e .
python -m local_retrieval
```

查询「预算审批」时，预算规则排在第一位。结果包含文档 ID、原文和分数。

1. **文档索引**。用 `fit_transform` 从原文学习词表和 TF-IDF 权重，得到每条文档的向量。词项是相邻两个字符，例如「预算」和「审批」。
2. **查询转换**。用同一个 `vectorizer` 的 `transform` 把查询映射到已建好的词表。
3. **相似度**。用余弦相似度给每条文档打分。查询与文档没有共享词项时得分为零。
4. **Top K**。按分数降序取前 K 条。示例保留零分项，便于观察文档分数的差异。

TF-IDF 衡量词项重合。查询与文档使用不同措辞时，即使含义相近也可能零分。语义嵌入用于表示这类语义关系。

## RAG Eval

在实战目录运行 `python evals/run_eval.py`。用例包含问题、标注的证据 ID 和答案必须包含的事实。

```json
{
  "question": "预算超过 3000 元怎么办？",
  "relevant_doc_ids": ["club_rule_2026"],
  "required_fact": "二次审批"
}
```

| 检查 | 通过条件 | 如何定位 |
| --- | --- | --- |
| Retrieval | Top K 中至少一条正分文档的 ID 在 `relevant_doc_ids` 中 | `retrieval_hit` 为 `false` 时，检查检索结果，生成层记为 `null` |
| Generation | 答案含 `required_fact`，且能从命中的标注文档中逐字找到 | `retrieval_hit` 为 `true` 且 `generation_pass` 为 `false` 时，检查回答生成 |

示例用排名第一的正分文档原文作答。逐字匹配适用于这个摘录式示例，自由改写的答案需要按证据检查语义。

## 测试

```bash
python -m pip install -e '.[dev]'
python -m pytest -q
```
