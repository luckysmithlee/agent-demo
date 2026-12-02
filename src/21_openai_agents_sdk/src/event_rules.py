"""协会规则查询，供 SDK 工具等调用方复用。"""


def find_event_rule(topic: str) -> str:
    """按主题键返回虚构的协会规则，未收录时返回明确的缺失提示。"""
    rules = {
        "budget": "预算超出上限需要二次审批。",
        "publish": "公开发布前需要负责人批准。",
    }
    return rules.get(topic, "No rule found.")
