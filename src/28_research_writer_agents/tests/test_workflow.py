import json

import pytest

from research_writer_agents import SearchHit, research, run, write


def test_run_hands_off_only_research_json():
    hit = SearchHit("公告", "https://club.example/notice", "周六举行。附件含内部备注。")
    calls = []

    def search(topic):
        calls.append(topic)
        return [hit]

    def research_model(messages):
        payload = json.loads(messages[-1]["content"])
        assert payload["topic"] == "活动的新安排"
        assert payload["evidence"][0]["excerpt"] == hit.excerpt
        return {"content": json.dumps({
            "facts": [{"text": "活动周六举行。", "source_ids": ["S1"]}],
            "uncertainties": ["场地未确定。"],
        })}

    def writer_model(messages):
        assert [message["role"] for message in messages] == ["system", "user"]
        assert json.loads(messages[-1]["content"]) == {
            "facts": [{"id": "F1", "text": "活动周六举行。", "source_ids": ["S1"]}],
            "sources": [{"id": "S1", "title": hit.title, "url": hit.url}],
            "uncertainties": ["场地未确定。"],
        }
        return {"content": json.dumps({
            "title": "活动时间",
            "paragraphs": [{"text": "周六有活动。", "fact_ids": ["F1"]}],
            "uncertainties": ["场地未确定。"],
        })}

    report, article = run("活动的新安排", search=search, research_complete=research_model, writer_complete=writer_model)
    assert calls == ["活动的新安排"]
    assert report.sources[0].url == hit.url
    assert article.paragraphs[0].text == "周六有活动。"


def test_research_rejects_unknown_source():
    with pytest.raises(ValueError, match="事实引用必须对应"):
        research(
            "活动", search=lambda _: [SearchHit("公告", "https://club.example/notice", "周六举行。")],
            complete=lambda _: {"content": '{"facts":[{"text":"周六举行。","source_ids":["S2"]}],"uncertainties":[]}'},
        )


def test_empty_research_can_be_written_but_unconfirmed_items_must_survive():
    def no_research_model(_messages):
        pytest.fail("没有可用证据时无需模型整理")

    report = research("活动", search=lambda _: [], complete=no_research_model)
    assert report.facts == report.sources == []
    assert report.uncertainties
    content = json.dumps({"title": "资料待补充", "paragraphs": [], "uncertainties": report.uncertainties})
    assert write(report, complete=lambda _: {"content": content}).uncertainties == report.uncertainties
    with pytest.raises(ValueError, match="保留未确认事项"):
        write(report, complete=lambda _: {"content": '{"title":"活动","paragraphs":[],"uncertainties":[]}'})


def test_writer_rejects_tool_requests():
    report = research("活动", search=lambda _: [], complete=lambda _: pytest.fail("无需调用研究模型"))
    with pytest.raises(ValueError, match="不接受模型工具调用"):
        write(report, complete=lambda _: {"tool_calls": [{"function": {"name": "search_web"}}]})
