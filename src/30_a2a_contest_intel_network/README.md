# 30 协会比赛情报 Agent 网络

Coordinator（Agent A）要回答「协会近期有哪些比赛可以参加、该怎么准备」。它自己既不检索也不写计划，而是通过 A2A 协议调用两个独立服务：比赛发现服务（Agent B）查找可报名的比赛，技术准备服务（Agent C）根据比赛生成备赛计划。Coordinator 不知道 B、C 的内部实现，只经历四个步骤：发现能力 → 提交任务 → 接收状态 → 接收产物。

本实战用进程内的请求/响应对象模拟 HTTP，不依赖网络和模型。重点不在业务逻辑，而在协议边界上必须定义清楚的八件事：认证、任务 ID、超时、产物大小、重试、取消、版本、链路关联 ID。每一项都有对应的测试。 [设计文档](docs/a2a-network-design.md)

```mermaid
sequenceDiagram
    participant A as Coordinator（A）
    participant B as 比赛发现服务（B）
    participant C as 技术准备服务（C）
    A->>B: GET /.well-known/agent-card.json
    B-->>A: Agent Card（技能、协议版本、安全方案）
    A->>C: GET /.well-known/agent-card.json
    C-->>A: Agent Card
    A->>B: message/send（Bearer、A2A-Version、traceparent、Idempotency-Key）
    B-->>A: Task（working）
    loop 轮询直到终态或预算用完
        A->>B: tasks/get
        B-->>A: Task（working / completed）
    end
    A->>C: message/send（把 B 的产物作为输入）
    loop 轮询直到终态
        A->>C: tasks/get
        C-->>A: Task（completed）+ Artifact
    end
```

## 八个设计问题

| 设计问题 | 本实战的决定 | 测试 |
| --- | --- | --- |
| auth | Bearer 令牌声明受众、最小作用域和过期时间；发给 B 的令牌不能调用 C；身份未被接受返回 401，权限不足返回 403；Agent Card 公开可读，其余请求都要认证 | `test_protocol.py` |
| task id | 任务 ID 由服务端生成（UUID），客户端不能指定；调用方另持幂等键让重试命中同一任务；`contextId` 把同一业务过程中的多个任务归组 | `test_tasks.py` |
| timeout | 三层各自独立：单次请求超时（客户端）、任务处理时限（服务端，超时后任务进入 `failed`）、等待预算（Coordinator，用完后取消任务）。客户端超时不等于任务失败 | `test_tasks.py` |
| artifact size | 服务端限制内联产物总量（64 KiB），超限任务失败；客户端另设响应体上限兜底；大产物改为按引用交付，下载时核对声明大小并校验 sha256 | `test_artifacts.py` |
| retry | 只重试可安全重复的调用（查询、取消、带幂等键的提交）；只对可能自行恢复的错误重试（连接中断、429、502/503/504）；指数退避加随机抖动，尊重 `Retry-After` | `test_retry.py` |
| cancellation | `tasks/cancel` 把可取消状态迁移为 `canceled` 并停止后台处理；重复取消幂等；终态任务返回 `TaskNotCancelableError`；完成与取消同时到达时先到者生效 | `test_tasks.py` |
| version | 协议版本用 `A2A-Version` 请求头协商（Major.Minor），不支持返回 400 + `VersionNotSupportedError`；Agent Card 的 `version` 标识服务发布版本；技能另有输入契约版本，不符时任务被 `rejected` | `test_auth_version_trace.py` |
| trace correlation id | 每次协调生成 W3C `traceparent`，每跳新的 span id、同一个 trace id；服务端日志、任务元数据和错误详情都带 trace id | `test_auth_version_trace.py` |

## 运行

需要 Python 3.10+ 和 `uv`。从仓库根目录进入实战目录。示例使用固定的虚构比赛数据，不访问网络，也不调用模型。

```bash
cd src/30_a2a_contest_intel_network
uv run python -m contest_intel_network
uv run python -m contest_intel_network --scenario retry --json
```

默认依次运行五个场景，每个场景输出同一份报告：

| 场景 | 观察点 |
| --- | --- |
| `normal` | 两个服务各创建一个任务，Coordinator 先发现卡片，再提交、轮询、取回产物 |
| `timeout` | B 处理时间超过 Coordinator 的等待预算，任务被取消，B 的业务代码收到取消 |
| `retry` | 第一次提交在途中丢失，客户端用同一个幂等键重试，B 只创建一个任务 |
| `oversized` | C 的内联产物超过 64 KiB，任务以 `ARTIFACT_TOO_LARGE` 失败，报告降级为 `partial`，比赛清单仍然可用 |
| `reference` | 同样的产物改为 URI 引用，Coordinator 下载后校验摘要，报告为 `ok` |

`--json` 输出完整报告，含 `trace_id`、每个步骤的 `attempts`、`polls`、`state` 和 `error`。

## 测试

```bash
uv run --extra dev pytest -q
```

测试按设计问题分组。`tests/test_protocol.py` 另有一项静态检查：Coordinator 模块不引用任何服务实现模块。

## 本篇检查清单

- [ ] 能说出 Agent Card 公开了哪些信息，以及为什么读取卡片不需要认证。
- [ ] 能解释 401 与 403 的区别，以及令牌为什么要声明受众。
- [ ] 能区分请求 ID、幂等键、任务 ID、上下文 ID 和 trace ID 各自的作用。
- [ ] 能解释为什么客户端超时后不能直接判定任务失败。
- [ ] 能说明哪些调用可以自动重试，以及提交任务为什么需要幂等键。
- [ ] 能描述取消与完成同时到达时的处理规则。
- [ ] 能区分协议版本、Agent Card 版本和技能契约版本。
- [ ] 能用 trace id 把两个服务的日志串成一条链路。
