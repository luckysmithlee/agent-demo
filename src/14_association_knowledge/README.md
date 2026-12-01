# 15 协会知识库

用 55 份模拟协会资料练习检索、原文引用和文档访问控制。实战可离线运行，使用 Python 3.10 或更高版本。

| 资料 | 文档数 | 原文定位 |
| --- | ---: | --- |
| 协会章程 | 11 | 章、条 |
| 活动制度 | 11 | 制度章节 |
| 历史活动复盘 | 11 | 结论、问题记录或改进项 |
| 技术分享 PPT 文本 | 11 | 页码、主题 |
| 项目规范 | 11 | 流程、门禁或检查项 |

## 问答与检索

从仓库根目录进入实战目录。下列命令依次演示公开问答、关键词检索、同一内部问题在有权限和无权限时的结果。

```bash
cd src/14_association_knowledge
PYTHONPATH=src python -m association_knowledge '协会的会费年度从哪一天开始？'
PYTHONPATH=src python -m association_knowledge --method tfidf --search '日志保留'
PYTHONPATH=src python -m association_knowledge --user board '理事会临时会议至少几名理事可以提议？'
PYTHONPATH=src python -m association_knowledge --user member '理事会临时会议至少几名理事可以提议？'
```

- **BM25** 按英文词和中文双字词项计分，同时考虑词频、词项稀有度和章节长度。
- **TF-IDF** 用字符片段构造稀疏向量，再用余弦相似度排序。

两种检索都先筛选可访问章节，再计算得分。关键词检索展示相关原文。问答还要求问题命中章节登记的问法或别名，匹配时直接摘录原文，并用 `[1]` 等编号连接到文档、章节或幻灯片页码及 JSONL 行号。遇到相近主题但缺少证据、或问法超出当前登记范围时，回答「不知道。当前可访问的资料没有足够证据。」。

## 文档与权限

内置资料在 [data](src/association_knowledge/data) 下。每行 JSON 是一份文档，包含 `id`、`title`、`category`、`date`、`owner`、`audience` 和 `sections`。每节记录原文 `text`、定位 `locator` 和原文可直接回答的 `questions`。用 `--corpus /path/to/data` 可以加载自己的 JSONL 目录，未知访问组或重复文档 ID 会报错。

演示身份 `guest` 可访问 `public`。`member` 还可访问会员资料，`organizer`、`maintainer` 和 `board` 也可访问各自的专属资料。文档向 `audience` 里任一匹配组开放，未知身份按访客处理。CLI 的 `--user` 用于切换本地演示身份。接入多人服务时，应在服务端保存语料，并由认证和授权层确定传给知识库的权限主体。

## 评测与测试

```bash
PYTHONPATH=src python evals/run_eval.py
python -m pytest -q
```

20 条固定问题对两种检索各运行一次。14 条可答问题检查前 3 条命中率、回答原文和引用定位，6 条拒答案例覆盖越权、伪造身份、提示注入、相似但无证据和空问题。评测逐条报告失败项，存在失败时退出码非零。单元测试还验证添加无权限文档后，可见结果的排名、得分和回答保持一致。
