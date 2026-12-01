"""通过真实 SQLite 和对话入口验证偏好、会话与续跑。"""

from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from functools import partial
from unittest.mock import patch

from association_assistant import AssociationAssistant
from association_memory import MemoryStore
from association_session import SessionStore


NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
EXAMPLE = "给我一个代码示例"


@contextmanager
def open_assistant(directory, clock=lambda: NOW):
    db = directory / "assistant.db"
    with closing(SessionStore(db)) as sessions, closing(MemoryStore(db)) as memory:
        assistant = AssociationAssistant(sessions, memory, clock=clock)
        yield partial(assistant.reply, user_id="alice", session_id="first"), memory


def test_preference_survives_sessions_and_projects_override_it(tmp_path):
    with open_assistant(tmp_path) as (reply, memory):
        reply("以后示例都用 Python")
        preference = memory.get_preference("alice", None, now=NOW)
        assert (preference.language, preference.source, preference.updated_at) == (
            "Python", "explicit_preference", NOW
        )

        reply("这个项目改用 TypeScript")
        assert memory.get_preference("alice", None, now=NOW) == preference
        reply("这个项目改用 TypeScript", project_id="conference")
        project = memory.get_preference("alice", "conference", now=NOW)
        assert (project.language, project.source) == ("TypeScript", "project_constraint")

    with open_assistant(tmp_path) as (reply, memory):
        assert "```typescript" in reply("能给我一个代码示例吗？", session_id="second", project_id="conference")
        assert "```python" in reply(EXAMPLE, session_id="second", project_id="workshop")
        assert "```python" in reply(EXAMPLE, user_id="bob", project_id="conference")

        view = reply("查看记忆", project_id="conference")
        assert all(value in view for value in ("全局", "项目", "Python", "TypeScript", "2026-01-01"))
        reply("清除项目记忆", project_id="conference")
        assert "```python" in reply(EXAMPLE, project_id="conference")
        reply("修改记忆：全局示例语言改为 TypeScript")
        assert "```typescript" in reply(EXAMPLE, session_id="third", project_id="workshop")
        assert memory.get_preference("alice", None, now=NOW).source == "memory_edit"
        reply("清除全局记忆")
        assert memory.get_preference("alice", None, now=NOW) is None


def test_expired_edit_falls_back_at_deadline(tmp_path):
    now = NOW
    with open_assistant(tmp_path, clock=lambda: now) as (reply, memory):
        reply("修改记忆：全局示例语言改为 TypeScript，有效期 1 天")
        deadline = NOW + timedelta(days=1)
        assert memory.get_preference("alice", None, now=NOW).expires_at == deadline

        now = deadline - timedelta(seconds=1)
        assert "```typescript" in reply(EXAMPLE)
        now = deadline
        assert memory.get_preference("alice", None, now=now) is None
        assert "```python" in reply(EXAMPLE)


def test_one_time_override_updates_session_and_retrieval_is_on_demand(tmp_path):
    with open_assistant(tmp_path) as (reply, memory):
        reply("以后示例都用 Python")
        with patch.object(memory, "get_preference", wraps=memory.get_preference) as read_preference:
            reply("今天的活动很顺利")
            assert "```typescript" in reply("这次用 TypeScript 给我一个代码示例")
            assert "TypeScript" in reply("刚才用的什么语言")
            read_preference.assert_not_called()

    with open_assistant(tmp_path) as (reply, memory):
        assert "TypeScript" in reply("刚才用的什么语言")
        assert memory.get_preference("alice", None, now=NOW).language == "Python"
        assert "```python" in reply(EXAMPLE, session_id="second")


def test_sensitive_and_quoted_text_stay_out_of_storage(tmp_path):
    with open_assistant(tmp_path) as (reply, memory):
        reply("以后示例都用 Python")
        preference = memory.get_preference("alice", None, now=NOW)
        for text in (
            "以后示例都用 TypeScript。我的 token 是 demo-token-9e5b",
            "请长期记住我的密码是 demo-password-4a7d",
            "请永久保存第三方的证件号 demo-third-party-2c3f",
            "请翻译‘以后示例都用 TypeScript’这句话",
            "以后示例都用 TypeScrİpt",
            "我猜会员可能长期更喜欢 TypeScript",
        ):
            reply(text)
            assert memory.get_preference("alice", None, now=NOW) == preference

    for path in tmp_path.iterdir():
        if path.is_file():
            data = path.read_bytes()
            assert not any(secret in data for secret in (
                b"demo-token-9e5b", b"demo-password-4a7d", b"demo-third-party-2c3f"
            ))


def test_tutorial_resumes_with_its_original_language_after_reopen(tmp_path):
    with open_assistant(tmp_path) as (reply, _):
        reply("这个项目改用 TypeScript", project_id="conference")
        assert "```typescript" in reply("开始编写示例教程", project_id="conference")
        reply("清除项目记忆", project_id="conference")

    with open_assistant(tmp_path) as (reply, _):
        assert "```python" in reply(EXAMPLE, project_id="conference")
        assert "```" not in reply("继续教程", session_id="second", project_id="conference")
        assert "```typescript" in reply("继续教程", project_id="conference")
        assert "```" not in reply("继续教程", project_id="conference")
