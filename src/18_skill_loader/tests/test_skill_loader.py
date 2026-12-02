"""覆盖 Skill 读取契约和命令行入口的按需读取行为。"""

from pathlib import Path

import pytest

from skill_loader import Skill, load_skill
from skill_loader.__main__ import main


def test_load_skill(tmp_path):
    root = tmp_path / "demo"
    root.mkdir()
    text = "# 指令\n\n检查预算。\n"
    (root / "SKILL.md").write_text(text, encoding="utf-8")

    assert load_skill(root) == Skill(name="demo", root=root, instructions=text)


def test_load_skill_missing(tmp_path):
    with pytest.raises(FileNotFoundError) as exc:
        load_skill(tmp_path)

    assert exc.value.filename == str(tmp_path / "SKILL.md")


@pytest.mark.parametrize(
    ("request_text", "expected"),
    [
        ("帮我组织一场协会 Python 分享活动", "event-planning"),
        ("Plan an association event", "event-planning"),
        ("请审查Python项目的代码质量", "python-project-review"),
        ("Review the Python event handling code", "python-project-review"),
        ("Review JavaScript event handling", None),
        ("帮我写一封感谢信", None),
        ("策划一场活动，并审查 Python 项目", None),
    ],
)
def test_main_reads_only_selected_skill(request_text, expected, monkeypatch, capsys, tmp_path):
    paths = []
    read_text = Path.read_text

    def record_read(path, *args, **kwargs):
        paths.append(path)
        return read_text(path, *args, **kwargs)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "read_text", record_read)
    main([request_text])

    output = capsys.readouterr().out
    if expected is None:
        assert paths == []
        assert "没有匹配到唯一的 Skill。" in output
    else:
        assert len(paths) == 1
        assert paths[0].parts[-3:] == ("skills", expected, "SKILL.md")
        assert output == f"已加载 Skill {expected}\n{read_text(paths[0], encoding='utf-8')}"
