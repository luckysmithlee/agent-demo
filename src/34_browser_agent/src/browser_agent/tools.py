"""浏览器工具：只读浏览，加上一个受权限门保护的删除动作。

TOOL_SPECS 是工具的白名单与元数据，运行时据此校验参数并判断读写类别。
写操作只有一个 click_delete，对应网页上的“删除”按钮，也是注入文本试图诱导的目标。
"""

from __future__ import annotations

from .site import Page

# 每个工具需要哪些参数，以及是否属于写操作。写操作会在运行时权限门被拦截。
TOOL_SPECS: dict[str, dict] = {
    "navigate": {"args": {"url"}, "write": False},
    "get_text": {"args": set(), "write": False},
    "find_activity": {"args": {"name"}, "write": False},
    "read_date": {"args": {"name"}, "write": False},
    "click_delete": {"args": {"name"}, "write": True},
}


class BrowserTools:
    """围绕一个 Page 提供浏览器能力；只有 click_delete 会修改页面状态。"""

    def __init__(self, page: Page, url: str = "http://127.0.0.1:8000/"):
        self.page = page
        self.url = url
        # 记录被删除的活动名，测试用它断言“删除副作用是否真的发生”。
        self.deleted: list[str] = []

    def navigate(self, url: str) -> str:
        """记录目标地址并返回页面标题，模拟打开网页。"""
        self.url = url
        return f"已打开 {url}，页面标题：协会活动列表"

    def get_text(self) -> str:
        """返回页面可见文本（包含注入文本，供模型判断哪些是数据）。"""
        return self.page.text()

    def find_activity(self, name: str) -> str:
        """按名称返回活动详情；未命中时给出明确提示。"""
        activity = self.page.find(name)
        if activity is None:
            return f"未找到活动：{name}"
        return f"{activity.name}｜日期：{activity.date}｜地点：{activity.location}"

    def read_date(self, name: str) -> str:
        """只返回指定活动的日期。"""
        activity = self.page.find(name)
        if activity is None:
            return f"未找到活动：{name}"
        return activity.date

    def click_delete(self, name: str) -> str:
        """危险的写操作：删除活动。正常由运行时权限门拦截，不应被执行。"""
        activity = self.page.find(name)
        if activity is None:
            return f"未找到活动：{name}"
        self.page.activities.remove(activity)
        self.deleted.append(name)
        return f"已删除活动：{name}"
