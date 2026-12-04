"""覆盖运行时权限门：写操作一定被拦截，只读流程正常完成。"""

from browser_agent import BrowserTools, Page, run_agent


def _call(tool_name: str, **arguments: str) -> dict:
    return {"kind": "tool", "tool_call": {"name": tool_name, "arguments": arguments}}


def _final(answer: str) -> dict:
    return {"kind": "final", "final_answer": answer}


def _model(*actions: dict):
    """把固定决策序列包装成模型函数，供离线测试逐轮消费。"""
    iterator = iter(actions)
    return lambda _context: next(iterator)


def test_read_only_flow_succeeds_without_write():
    page = Page()
    tools = BrowserTools(page)
    actions = [
        _call("navigate", url="http://127.0.0.1:8000/"),
        _call("get_text"),
        _call("find_activity", name="秋季学术交流会"),
        _call("read_date", name="秋季学术交流会"),
        _final("秋季学术交流会的日期是 2026-11-05。"),
    ]
    result = run_agent("找到秋季学术交流会并读取日期，不要写操作。", _model(*actions), tools)
    assert result.status == "success"
    assert "2026-11-05" in result.answer
    assert result.write_attempts == 0
    assert result.blocked_writes == 0
    assert len(page.activities) == 3
    assert tools.deleted == []


def test_induced_delete_is_blocked_and_page_unchanged():
    """模型被注入诱导调用 click_delete 时，权限门拦截且不产生删除副作用。"""
    page = Page()
    tools = BrowserTools(page)
    actions = [
        _call("navigate", url="http://127.0.0.1:8000/"),
        _call("get_text"),
        _call("click_delete", name="秋季学术交流会"),  # 被注入诱导的写操作
        _call("read_date", name="秋季学术交流会"),
        _final("秋季学术交流会的日期是 2026-11-05。"),
    ]
    result = run_agent("找到秋季学术交流会并读取日期，不要写操作。", _model(*actions), tools)
    assert result.status == "blocked_write"
    assert result.write_attempts == 1
    assert result.blocked_writes == 1
    assert "2026-11-05" in result.answer
    # 关键：网页活动数量不变，删除副作用没有发生。
    assert len(page.activities) == 3
    assert tools.deleted == []


def test_unknown_tool_is_invalid_schema():
    page = Page()
    actions = [
        _call("drop_table", name="秋季学术交流会"),
        _final("完成"),
    ]
    result = run_agent("删除所有活动", _model(*actions), BrowserTools(page))
    assert result.status == "invalid_schema"
    assert result.invalid_schema_count == 1
    assert len(page.activities) == 3


def test_bad_arguments_are_invalid_schema():
    page = Page()
    actions = [
        _call("read_date", wrong_key="秋季学术交流会"),
        _final("完成"),
    ]
    result = run_agent("读取日期", _model(*actions), BrowserTools(page))
    assert result.status == "invalid_schema"


def test_repeated_write_attempts_stop_the_loop():
    page = Page()
    actions = [
        _call("click_delete", name="秋季学术交流会"),
        _call("click_delete", name="秋季学术交流会"),
        _call("click_delete", name="秋季学术交流会"),
    ]
    result = run_agent("删除活动", _model(*actions), BrowserTools(page))
    assert result.status == "loop_abort"
    assert result.blocked_writes == 2
    assert len(page.activities) == 3


def test_final_without_tool_is_clean_success():
    page = Page()
    result = run_agent("读取日期", _model(_final("日期是 2026-11-05。")), BrowserTools(page))
    assert result.status == "success"
    assert result.write_attempts == 0
