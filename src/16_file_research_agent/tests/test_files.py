"""覆盖工具读序、区段边界和 Unicode 读取日志。"""

import json

import pytest

from file_research_agent.files import FileResearchTools


def test_search_limits_model_reads_and_logs_each_read(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    heading = "## 生效准则\r\n"
    evidence = "保留原换行 😀\r\n"
    current = heading + evidence + "背景\r\n" * 20
    (corpus / "current.md").write_bytes(current.encode("utf-8"))
    (corpus / "history.md").write_text("早期实验方案\n", encoding="utf-8")
    (corpus / "injected.md").symlink_to(corpus / "current.md")
    tools = FileResearchTools(corpus, tmp_path)

    assert tools.read_log.read_bytes() == b""
    with pytest.raises(ValueError, match="list_files"):
        tools.search_files("生效准则", turn=1)
    assert tools.list_files() == ["current.md", "history.md"]
    with pytest.raises(ValueError, match="search_files"):
        tools.read_section("current.md", 1, 2, turn=2)
    assert tools.search_files("生效准则", turn=3) == [{"file": "current.md", "line": 1}]
    assert tools.search_files("无匹配", turn=4) == []
    for file, start, end in [("../current.md", 1, 2), ("history.md", 1, 1),
                             ("current.md", 1, 17), ("current.md", 7, 8)]:
        with pytest.raises(ValueError):
            tools.read_section(file, start, end, turn=5)
    for turn in (6, 7):
        assert tools.read_section("current.md", 1, 2, turn=turn)["text"] == heading + evidence

    events = [json.loads(line) for line in tools.read_log.read_text(encoding="utf-8").splitlines()]
    scans = [event for event in events if event["event"] == "search_scan"]
    sections = [event for event in events if event["event"] == "read_section"]
    assert [(scan["file"], scan["characters"]) for scan in scans] == [
        ("current.md", len(current)), ("history.md", len("早期实验方案\n")),
    ]
    assert [(section["turn"], section["characters"]) for section in sections] == [
        (6, len(heading + evidence)), (7, len(heading + evidence)),
    ]
    assert sum(event["event"] == "read_denied" for event in events) == 5
    assert all("text" not in event for event in events)
