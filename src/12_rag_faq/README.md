# 12 RAG-FAQ

把活动 FAQ、部署手册、客户端代码和服务清单组成一个小型知识库。输入问题后，程序检索相关片段并组装带出处编号的模型提示词。示例可离线运行。

| 内容 | 分块单位 | 保留的信息 |
| --- | --- | --- |
| FAQ | 一组问题和答案 | 原问题和完整答案留在同一片段 |
| Markdown 技术文档 | 一个 `#` 风格标题下的章节 | 父标题、当前标题和正文。代码围栏里的 `#` 不会开始新章节 |
| Python 代码 | 一个顶层函数或类 | 装饰器和完整定义。方法和嵌套定义随外层定义保留 |
| CSV 表格 | 一条逻辑数据行 | 每个片段都带表头，保持列顺序、空字段和带引号的多行单元格。列数不符时报告错误 |

## 运行

从仓库根目录进入实战目录。四个问题分别命中 FAQ、文档、代码和表格。

```bash
cd src/12_rag_faq
PYTHONPATH=src python -m rag_faq '如何更换参会人？'
PYTHONPATH=src python -m rag_faq '健康检查'
PYTHONPATH=src python -m rag_faq 'build_retry_delay'
PYTHONPATH=src python -m rag_faq '媒体素材的响应时限'
```

检索比较问题与各片段的词项，英文和数字按词，连续中文按相邻两字。片段标题的匹配权重更高。组装提示词时保留片段和来源，便于追溯。命中为空时，程序直接提示资料不足。

要接入自己的资料，可从 `rag_faq` 导入四个分块函数。它们返回带 `kind`、`source`、`label` 和 `text` 的 `Chunk` 列表。合并列表后传给 `retrieve(question, chunks)`。

## 测试

```bash
python -m pip install -e '.[dev]'
python -m pytest -q
```
