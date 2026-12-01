"""用本地规则处理协会代码示例、语言偏好和可恢复的两步教程。"""

import argparse
import re
import sys
from collections.abc import Callable
from contextlib import closing
from datetime import datetime, timedelta, timezone

from association_memory import LANGUAGES, Language, MemoryStore, PreferenceSource
from association_session import SessionStore, TutorialCheckpoint


_LANGUAGES = {language.lower(): language for language in LANGUAGES}
_LANGUAGE = r"\s*(?P<language>(?a:" + "|".join(LANGUAGES) + "))"
_PREFERENCE = re.compile(
    r"(?:(?:(?:请)?(?:长期)?记住[：:]?\s*)?以后(?:代码)?示例都用|(?P<project>这个项目)改用)"
    + _LANGUAGE,
    re.IGNORECASE,
)
_EDIT = re.compile(
    r"修改记忆[：:]\s*(?P<scope>全局|项目)示例语言改为" + _LANGUAGE
    + r"(?:[，,]\s*有效期\s*(?P<days>[1-9][0-9]{0,3})\s*天)?",
    re.IGNORECASE,
)
_EXAMPLE = re.compile(
    rf"(?:这次(?:请)?用{_LANGUAGE}\s*)?(?:请|能|可以)?(?:给我?|写|生成|来)?"
    r"(?:一个|个|一段)?(?:签到去重的)?代码示例(?:吗|吧)?",
    re.IGNORECASE,
)
_SOURCES: dict[PreferenceSource, str] = {
    "explicit_preference": "稳定偏好",
    "project_constraint": "项目约束",
    "memory_edit": "手动修改",
}
_EXAMPLES: dict[Language, tuple[str, str]] = {
    "Python": (
        'def unique_attendees(names: list[str]) -> list[str]:\n'
        '    return list(dict.fromkeys(names))',
        'assert unique_attendees(["小林", "小周", "小林"]) == ["小林", "小周"]',
    ),
    "TypeScript": (
        'function uniqueAttendees(names: string[]): string[] {\n'
        '  return [...new Set(names)];\n'
        '}',
        'const actual = uniqueAttendees(["小林", "小周", "小林"]);\n'
        'if (JSON.stringify(actual) !== JSON.stringify(["小林", "小周"])) {\n'
        '  throw new Error("签到去重结果有误");\n'
        '}',
    ),
}
_HELP = (
    "可以说“给我一个代码示例”“以后示例都用 Python”“这个项目改用 TypeScript”"
    "“查看记忆”“修改记忆：全局示例语言改为 TypeScript”或“开始编写示例教程”。"
    "长期记忆只接受 Python 或 TypeScript 示例语言。"
)


def _code(language: Language, *, verify: bool = False) -> str:
    definition, assertion = _EXAMPLES[language]
    body = f"{definition}\n\n{assertion}" if verify else definition
    return f"```{language.lower()}\n{body}\n```"


class AssociationAssistant:
    """用调用者提供的用户、会话和项目 ID 处理一轮输入。"""

    def __init__(
        self,
        sessions: SessionStore,
        memory: MemoryStore,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self.sessions = sessions
        self.memory = memory
        self.clock = clock

    def reply(self, text: str, *, user_id: str, session_id: str, project_id: str | None = None) -> str:
        """处理明确指令，只向存储层传入已识别的语言和结构化状态。"""
        request = text.strip().rstrip("。！？.!?").rstrip()
        preference = _PREFERENCE.fullmatch(request)
        edit = _EDIT.fullmatch(request)
        write = edit or preference
        if write:
            if edit:
                project = edit["scope"] == "项目"
                source: PreferenceSource = "memory_edit"
                ttl = timedelta(days=int(edit["days"])) if edit["days"] else None
            else:
                project = write["project"] is not None
                source = "project_constraint" if project else "explicit_preference"
                ttl = None

            if project and project_id is None:
                return "请先指定项目，再保存项目偏好。"
            scope = "项目" if project else "全局"
            language = _LANGUAGES[write["language"].lower()]
            self.memory.set_preference(
                user_id, project_id if project else None, language, source, now=self.clock(), ttl=ttl
            )
            return f"已保存{scope}示例语言 {language}。"

        if request in {"查看记忆", "查看 Memory"}:
            now = self.clock()
            scopes = [("全局", None)]
            if project_id is not None:
                scopes.append(("项目", project_id))
            lines = []
            for scope, key in scopes:
                saved = self.memory.get_preference(user_id, key, now=now)
                if saved is None:
                    lines.append(f"{scope}示例语言未设置")
                    continue
                expiry = saved.expires_at.isoformat() if saved.expires_at else "长期有效"
                lines.append(
                    f"{scope}示例语言 {saved.language}｜来源 {_SOURCES[saved.source]}"
                    f"｜更新于 {saved.updated_at.isoformat()}｜有效期 {expiry}"
                )
            return "\n".join(lines)

        if request in {"清除全局记忆", "清除项目记忆"}:
            project = request == "清除项目记忆"
            if project and project_id is None:
                return "请先指定项目，再清除项目偏好。"
            scope = "项目" if project else "全局"
            deleted = self.memory.delete_preference(user_id, project_id if project else None)
            return f"已清除{scope}示例语言。" if deleted else f"{scope}示例语言未设置。"

        example = _EXAMPLE.fullmatch(request)
        if not example and request not in {"刚才用的什么语言", "开始编写示例教程", "继续教程"}:
            return _HELP

        with self.sessions.turn(user_id, session_id, project_id) as state:
            if request == "刚才用的什么语言":
                language = state.last_example_language
                return f"刚才用的是 {language}。" if language else "当前会话还没有代码示例。"

            if request == "继续教程":
                if state.checkpoint is None:
                    return "当前会话没有待继续的教程。"
                language = state.checkpoint.language
                state.checkpoint = None
                state.last_example_language = language
                code = _code(language, verify=True)
                return f"第 2 步｜验证去重后保留首次签到的顺序。\n\n{code}\n\n教程已完成。"

            if example:
                requested = example["language"]
                language = (
                    _LANGUAGES[requested.lower()] if requested else self._example_language(user_id, project_id)
                )
                state.last_example_language = language
                return f"协会活动签到去重\n\n{_code(language)}"

            # 同一教程重试时沿用 checkpoint 的语言，隔离运行中发生的偏好变化。
            if state.checkpoint is None:
                state.checkpoint = TutorialCheckpoint(language=self._example_language(user_id, project_id))
            language = state.checkpoint.language
            state.last_example_language = language
            return f"第 1 步｜编写签到名单去重函数。\n\n{_code(language)}\n\n下次说“继续教程”即可添加验证。"

    def _example_language(self, user_id: str, project_id: str | None) -> Language:
        now = self.clock()
        saved = self.memory.get_preference(user_id, project_id, now=now)
        if saved is None and project_id is not None:
            saved = self.memory.get_preference(user_id, None, now=now)
        return saved.language if saved else "Python"


def main() -> None:
    """从标准输入读取逐轮指令，便于交互和复现实验。"""
    parser = argparse.ArgumentParser(description="记住示例语言的协会助手")
    parser.add_argument("--db", default="association-assistant.db", help="SQLite 文件路径")
    parser.add_argument("--user", default="member", help="会员 ID")
    parser.add_argument("--session", default="default", help="会话 ID")
    parser.add_argument("--project", help="当前项目 ID")
    args = parser.parse_args()
    with closing(SessionStore(args.db)) as sessions, closing(MemoryStore(args.db)) as memory:
        assistant = AssociationAssistant(sessions, memory)
        try:
            while (line := input("你> " if sys.stdin.isatty() else "").strip()) != "退出":
                if line:
                    print(assistant.reply(line, user_id=args.user, session_id=args.session, project_id=args.project))
        except EOFError:
            return


if __name__ == "__main__":
    main()
