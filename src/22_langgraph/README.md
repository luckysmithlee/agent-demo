# 22 LangGraph 显式状态图与 Durable Orchestration

当一个流程需要根据状态选择下一步、暂停等待人工决定，并在稍后继续运行时，可以用 LangGraph 显式描述执行路径。先用一个规则节点认识状态图，再用一个协会活动审批流程练习条件路由与持久化恢复。

## 最小状态图

- **State** 保存节点共享的数据。
- **Node** 读取状态并返回要更新的字段。节点可以执行规则、调用模型或访问工具。
- **Edge** 连接两个执行步骤。
- **Conditional Edge** 根据状态决定下一个节点。

下面的分类节点用字符串规则判断请求类型，运行时只需要 Python 和 LangGraph。

```python
from langgraph.graph import END, START, StateGraph
from typing_extensions import NotRequired, TypedDict


class State(TypedDict):
    user_input: str
    category: NotRequired[str]


def classify(state: State) -> dict[str, str]:
    text = state["user_input"].lower()
    category = "coding" if "code" in text else "general"
    return {"category": category}


graph = StateGraph(State)
graph.add_node("classify", classify)
graph.add_edge(START, "classify")
graph.add_edge("classify", END)

app = graph.compile()
print(app.invoke({"user_input": "Review this code"}))
# {'user_input': 'Review this code', 'category': 'coding'}
```

## 实战流程

```mermaid
flowchart LR
    START([开始]) --> PERM[权限检查]
    PERM -->|有权限| ANALYZE[分析并生成草案]
    PERM -->|无权限| END([结束])
    ANALYZE --> APPROVAL[暂停并等待审批]
    APPROVAL -->|通过| EXECUTE[执行]
    APPROVAL -->|拒绝| END
    EXECUTE --> VERIFY[验证]
    VERIFY --> END
```

输入状态包括活动 `title` 和发起人 `role`。权限节点记录 `allowed`，只允许 `organizer` 进入分析节点。分析节点用规则生成 `draft`。审批恢复后记录 `approved`，通过时模拟发布，把标题写入 `published_title`，再检查写入是否符合预期并记录 `verified`。

在审批节点调用 `interrupt()` 后，LangGraph 暂停当前图并返回审批所需的数据。SQLite 检查点保存执行位置和状态，同一个数据库文件里的 `thread_id` 标识这条工作流。重新启动程序后可以用 `Command(resume=...)` 把审批结果交回该节点。示例用 `version="v2"` 分别读取状态和中断信息，用 `durability="sync"` 在进入下一步之前保存检查点。

恢复时，审批节点会从开头重新运行，原来的 `interrupt()` 调用会返回审批值。将外部写入放到审批之后，并给可能重试的写入设计幂等键，可以避免重复发布。这个练习中的发布和验证只操作图状态。 [中断](https://docs.langchain.com/oss/python/langgraph/interrupts) · [持久执行](https://docs.langchain.com/oss/python/langgraph/durable-execution)

## 运行与验证

在仓库根目录执行。需要 Python 3.10 或更新版本，无需 API 密钥。

```bash
cd src/22_langgraph
python -m pip install -e '.[dev]'

db="$(mktemp -d)/langgraph.sqlite"
python -m langgraph_practice --db "$db" start demo --role organizer --title 'Python 入门分享'
python -m langgraph_practice --db "$db" resume demo approve

python -m pytest -q
```

第一条工作流命令返回包含 `interrupts` 的 JSON，并退出进程。第二条命令读取同一线程的检查点，通过审批后执行和验证，最终状态中的 `verified` 为 `true`。试验新流程时使用新的线程 ID，再用 `reject` 恢复以观察审批拒绝，或以 `member` 身份发起以观察权限拒绝。

## 适用场景

固定业务流程中需要穿插 Agent、状态需要跨进程保留、人工审批会改变后续路径，或多分支流程要求显式控制执行拓扑时，状态图能把节点职责与跳转条件集中起来。调试时可以查看暂停位置和状态，评审时可以核对哪条路径有权执行，测试可以逐条覆盖分支。检查点可帮助追踪执行记录，生产审计还需要单独记录操作者和审批决定等业务事件。 [持久化](https://docs.langchain.com/oss/python/langgraph/persistence) · [图 API](https://docs.langchain.com/oss/python/langgraph/graph-api)

[示例代码](src/langgraph_practice.py)
