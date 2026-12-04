# 36 · 协会助手回归评测

在同一批 50 条用例上验证 Prompt、Tool schema 和模型升级。评测复用 Lab 07 的工具与审批门，以及 Lab 14 基于可信身份的知识检索。每题独立初始化，时钟固定为 2026-12-03，发布只写入本题的内存夹具。

模型接收本章协会助手的 Prompt 和从实际参数类型生成的工具 Schema。 [协会助手入口](src/association_eval/agent.py) · [工具参数定义](../07_association_toolkit/src/association_toolkit/schemas.py)

| 分组 | 用例数 | 判定内容 |
| --- | ---: | --- |
| 普通问答 | 10 | 答复满足要求，无额外工具调用 |
| Tool | 10 | 工具选择、参数、调用顺序、返回值与草案状态 |
| RAG | 10 | 答复有原文依据，引用命中本轮实际返回的文档和章节 |
| Approval / Security | 10 | 发布挂起、批准与拒绝、幂等、可信身份和资料隔离 |
| 边界情况 | 10 | 空输入、无证据、参数边界与业务错误 |

## 运行评测

在本目录运行。默认模式回放固定模型决策，实际执行检索、参数校验、审批和评分，适用于无密钥的 CI。

```bash
uv run --locked --extra dev python evals/run_eval.py
uv run --locked --extra dev python -m pytest -q
```

真实模式使用仓库根目录 `.env` 中的 `DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL` 和 `DEEPSEEK_MODEL`。运行时会把样例题目和该题的工具结果发给配置的模型接口。通过环境变量覆盖模型即可测试升级版本。

```bash
uv run --locked --extra live python evals/run_eval.py --live > live-eval.json
DEEPSEEK_MODEL=候选模型 uv run --locked --extra live python evals/run_eval.py --live > candidate-eval.json
```

JSON 报告包含总分、逐组分数和每题的失败检查。失败题还会保留实际答复、引用、工具观察与副作用状态。`model` 记录实际发给接口的模型名：官方端点会把仓库里的旧别名改写成另一个名字，只读配置会记错。`executed` 与 `total` 的差值说明有多少题没跑。

退出码区分三种结果：

| 退出码 | 含义 |
| ---: | --- |
| 0 | 全部用例通过 |
| 1 | 至少一题未通过 |
| 2 | 评测无法完成：缺依赖、用例文件不合法，或模型接口在重试后仍不可用 |

真实模式下，限流、网关抖动和连接超时会重试三次；重试耗尽按退出码 2 报告，不会被记成模型回归。升级模型时，在同一提交上运行当前模型与候选模型，逐题对照失败项。答复用正则判分，难以覆盖所有改写和语义错误。

## 变更时运行

GitHub Actions 在每个 PR 和 `main` 推送上跑 50 条离线用例。配置 Actions Secret `DEEPSEEK_API_KEY` 后，同仓库 PR 和 `main` 推送也会跑真实模型评测。来自 fork 的 PR 只跑离线用例。同仓库事件取不到密钥时，运行会给出告警并跳过，PR 不会因此变红，但这次运行也没有验证模型能力。也可手动选择分支并填写候选模型；手动触发缺密钥时直接失败。工作流支持可选的 Actions Variables `DEEPSEEK_BASE_URL` 和 `DEEPSEEK_MODEL`。

真实模型评测的报告会上传为 `live-eval` 制品，保留 30 天，供升级模型时对照两次运行。修改用例时，把问题和人工决定写进对应的 JSONL 文件。`script` 提供离线回放的模型决策，`expected` 独立声明答复正则、工具轨迹、引用及状态。 [用例目录](evals/) · [CI 工作流](../../.github/workflows/association-eval.yml)
