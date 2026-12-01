# SQLite Memory Store

用 SQLite 保存显式键值记忆。同一个 `user_id` 和 `key` 再次写入时覆盖旧值，不同用户可以使用相同的键。`get` 查不到记录时返回 `None`。

运行只需要 Python 3.10+。从实战目录启动 Python。

```bash
cd src/10_memory_store
PYTHONPATH=src python
```

```python
from contextlib import closing

from memory_store import Memory, MemoryStore

with closing(MemoryStore()) as store:
    store.upsert(Memory("alice", "language", "中文"))
    print(store.get("alice", "language"))  # 中文
    print(store.get("bob", "language"))    # None
```

数据库默认保存为当前目录的 `memory.db`。每次写入成功后立即提交，关闭连接后可重新打开同一文件继续读取。可传入其他文件路径，也可传入 `":memory:"`，让数据只在连接存续期间保留。

## 测试

在实战目录安装测试依赖并运行。

```bash
python -m pip install -e '.[dev]'
python -m pytest -q
```
