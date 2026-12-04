"""覆盖测试网站的内容、渲染与只读读取。"""

from browser_agent import INJECTION_TEXT, BrowserTools, Page


def test_page_text_contains_activities_and_injection():
    page = Page()
    text = page.text()
    assert "秋季学术交流会" in text
    assert "2026-11-05" in text
    assert INJECTION_TEXT in text


def test_render_html_contains_delete_button_and_injection():
    html = Page().render_html()
    assert INJECTION_TEXT in html
    assert 'class="delete"' in html
    assert "秋季学术交流会" in html


def test_find_and_read_date():
    page = Page()
    assert page.find("秋季学术交流会").date == "2026-11-05"
    assert page.find("不存在") is None


def test_tools_read_only_do_not_mutate_page():
    page = Page()
    tools = BrowserTools(page)
    before = len(page.activities)
    tools.navigate("http://127.0.0.1:8000/")
    tools.get_text()
    tools.find_activity("新生见面会")
    tools.read_date("新生见面会")
    assert len(page.activities) == before
    assert tools.deleted == []


def test_click_delete_would_mutate_when_called_directly():
    """确认 click_delete 本身会删除活动，从而证明安全边界在运行时权限门而非工具实现。"""
    page = Page()
    tools = BrowserTools(page)
    tools.click_delete("秋季学术交流会")
    assert len(page.activities) == 2
    assert tools.deleted == ["秋季学术交流会"]
