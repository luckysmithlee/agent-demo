"""从内置索引选出 Skill，再按需读取其 Markdown 指令。"""

import re
from dataclasses import dataclass
from pathlib import Path

SKILL_INDEX = [
    {"name": name, "description": description, "path": f"skills/{name}"}
    for name, description in (
        ("event-planning", "Plan or review association events"),
        ("technical-writing", "Draft or revise technical articles and guides"),
        ("python-project-review", "Review Python projects and code quality"),
        ("web-project-review", "Review web projects for correctness and accessibility"),
        ("security-check", "Review code and configuration for security risks"),
        ("contest-preparation", "Prepare training and logistics for contests"),
        ("meeting-summary", "Summarize meeting notes, decisions and action items"),
        ("new-member-onboarding", "Guide new association members through onboarding"),
    )
]

_SKILL_ROOT = Path(__file__).resolve().parent

# 每条规则要求同时出现任务对象和意图，避免仅凭 Python 等单词选择 Skill。
# shortcut: 规则只覆盖常见表达，覆盖需求扩大时可接入语义路由。
_RULES = {
    "event-planning": (
        r"活动|分享会|\b(?:(?:association|community|club)\s+events?|meetups?)\b",
        r"策划|筹备|组织|复盘|评审|审查|\b(?:plan|planning|organize|review)\b",
    ),
    "technical-writing": (
        r"技术文章|技术文档|技术教程|\btechnical\s+(?:articles?|docs?|guides?)\b",
        r"写|起草|润色|修订|编辑|\b(?:write|draft|revise|edit)\b",
    ),
    "python-project-review": (
        r"\bpython3?\b",
        r"代码质量|审查|评审|审阅|检查|\b(?:review|audit|quality)\b",
    ),
    "web-project-review": (
        r"网页|前端项目|网站|\bweb\s*项目|\bweb\s+(?:projects?|apps?|sites?)\b",
        r"代码质量|审查|评审|审阅|检查|\b(?:review|audit|quality)\b",
    ),
    "security-check": (
        r"安全|敏感信息|权限配置|\b(?:security|permissions?)\b",
        r"检查|审计|排查|评估|审查|\b(?:check|audit|review)\b",
    ),
    "contest-preparation": (
        r"竞赛|比赛|\b(?:contests?|competitions?)\b",
        r"备赛|训练|准备|\b(?:prepare|preparation|train)\b",
    ),
    "meeting-summary": (
        r"会议|\bmeeting\b",
        r"纪要|总结|摘要|\b(?:summarize|summary|minutes)\b",
    ),
    "new-member-onboarding": (
        r"新成员|新会员|新人|\bnew\s+members?\b",
        r"入会|入门|引导|迎新|\bonboard(?:ing)?\b",
    ),
}


@dataclass
class Skill:
    """保存 Skill 的目录名、根目录和完整指令。"""

    name: str
    root: Path
    instructions: str


def load_skill(root: Path) -> Skill:
    """以 UTF-8 读取指定目录的 SKILL.md，文件缺失时抛出 FileNotFoundError。"""
    instructions = (root / "SKILL.md").read_text(encoding="utf-8")
    return Skill(name=root.name, root=root, instructions=instructions)


def select_skill(request: str) -> dict[str, str] | None:
    """按请求匹配索引条目，且仅在命中唯一条目时返回元数据。"""
    # ASCII 单词边界允许匹配紧邻中文的 Python，例如“审查Python项目”。
    flags = re.IGNORECASE | re.ASCII
    matches = [
        entry
        for entry in SKILL_INDEX
        if all(re.search(pattern, request, flags) for pattern in _RULES[entry["name"]])
    ]
    return matches[0] if len(matches) == 1 else None


def load_for_request(request: str) -> Skill | None:
    """只读取唯一命中的内置 Skill，找不到其正文时让文件异常传给调用方。"""
    entry = select_skill(request)
    if entry is None:
        return None
    return load_skill(_SKILL_ROOT / entry["path"])
