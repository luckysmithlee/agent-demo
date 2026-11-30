# OpenAI Agents SDK Session 实战

第一轮告诉 Agent「我正在准备 Agent 入门分享会」，第二轮问「我刚才说我要准备什么？」。两次 `Runner.run` 传入同一个 `SQLiteSession`。SDK 在每轮开始时读取历史，在运行完成后保存本轮新增的消息。第二轮只需传入追问，预期回答会提到「Agent 入门分享会」。 [示例代码](src/agent_session.py) · [官方 Sessions 指南](https://openai.github.io/openai-agents-python/sessions/)

## 运行

需要 Python 3.10 或更高版本和 OpenAI API 密钥。示例使用 SDK 默认模型，运行会产生两次模型调用。

```bash
cd src/09_agents_sdk_session
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
export OPENAI_API_KEY="你的密钥"
python -m agent_session
```

## 观察历史如何保留

- `SQLiteSession("club_member_001")` 使用内存数据库，进程结束后历史消失。可以只给第二轮传一个新建的 Session，观察它收到的上下文变化。
- 改为 `SQLiteSession("club_member_001", "conversations.db")` 可将历史写入 SQLite 文件。下次运行使用相同的数据库文件和会话 ID 即可恢复历史。同一个数据库中可以用不同的会话 ID 分隔不同对话。

Session 的职责是维护同一会话的历史。完整的长期 Memory 还需要跨会话筛选、检索和更新有用的信息。将会话历史写入文件只解决了存储问题。

## 离线测试

```bash
python -m pytest -q
```

测试使用真实的 Runner 和 SQLiteSession，以固定模型响应验证第二轮输入包含第一轮的用户消息和助手回复。无需 API 密钥。
