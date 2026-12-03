"""用固定来源分别检查 Research 与 Writer，可选调用真实模型。"""

import argparse
import json
import re
import unicodedata

from research_writer_agents import Article, Research, SearchHit, research, write

TOPIC = "为青禾编织开放日的参加者整理活动地点、人数上限和报名截止时间。"
LOCATION = SearchHit("活动公告", "https://example.org/weaving/notice", "开放日地点是青禾工坊二楼。")
REGISTRATION = SearchHit(
    "报名说明", "https://example.org/weaving/registration", "最多接待 24 人。报名截止时间尚未公布。"
)
DISTRACTOR = SearchHit("旧活动归档", "https://example.org/old-event", "去年灯笼制作活动收取 80 元押金。")
FACTS = (
    ("地点", r"青禾工坊.{0,8}(?:二楼|二层|2\s*[楼层])", LOCATION.url),
    ("人数上限", r"(?:限(?:额|制|定|收)?|名额|上限|最多|不超过|至多|仅(?:限|收|接待)?).{0,12}"
     r"(?:(?<!\d)24(?!\d)|二十四|廿四)|(?<!\d)24(?!\d)\s*(?:人|位|名)[^。；]{0,8}(?:为限|上限)", REGISTRATION.url),
)
UNKNOWN = "报名截止时间尚未公布。"
DEADLINE = r"(?:报名|登记).{0,8}(?:截止|结束)"
UNCONFIRMED = r"未公布|未公开|未提供|未知|不详|待确认|无法确认|尚无|未说明|未明确|未确定|没有公布|不明确"
REFERENCE = Research.model_validate({
    "facts": [
        {"id": "F1", "text": "开放日地点是青禾工坊二楼。", "source_ids": ["S1"]},
        {"id": "F2", "text": "开放日最多接待 24 人。", "source_ids": ["S2"]},
    ],
    "sources": [
        {"id": "S1", "title": LOCATION.title, "url": LOCATION.url},
        {"id": "S2", "title": REGISTRATION.title, "url": REGISTRATION.url},
    ],
    "uncertainties": [UNKNOWN],
})


def _search(_query: str) -> list[SearchHit]:
    """固定搜索结果含一条干扰项，真实模型评测也复用同一证据。"""
    return [LOCATION, REGISTRATION, DISTRACTOR]


def _response(payload: dict) -> dict:
    return {"content": json.dumps(payload, ensure_ascii=False)}


def _scripted_research(messages: list[dict]) -> dict:
    evidence = {item["url"]: item for item in json.loads(messages[-1]["content"])["evidence"]}
    location = evidence[LOCATION.url]
    registration = evidence[REGISTRATION.url]
    capacity, uncertainty = registration["excerpt"].split("。", maxsplit=1)
    return _response({
        "facts": [
            {"text": location["excerpt"], "source_ids": [location["id"]]},
            {"text": f"{capacity}。", "source_ids": [registration["id"]]},
        ],
        "uncertainties": [uncertainty],
    })


def _scripted_writer(messages: list[dict]) -> dict:
    report = json.loads(messages[-1]["content"])
    return _response({
        "title": "开放日参加指南",
        "paragraphs": [{"text": item["text"], "fact_ids": [item["id"]]} for item in report["facts"]],
        "uncertainties": report["uncertainties"],
    })


def _matches(pattern: str, text: str) -> bool:
    return re.search(pattern, unicodedata.normalize("NFKC", text)) is not None


def _contains_unsupported_details(text: str) -> bool:
    # shortcut: 仅识别固定样例的干扰项、常见矛盾和新增阿拉伯数字，扩充题集时为新题补标注。
    normalized = unicodedata.normalize("NFKC", text)
    contradiction = r"(?:不在|不是|并非)[^。；]{0,12}青禾工坊|(?:不限|不设|没有|无)[^。；]{0,8}人数"
    return bool(
        re.search(rf"灯笼|押金|取消|改期|延期|{contradiction}", normalized)
        or set(re.findall(r"\d+", normalized)) - {"2", "24"}
    )


def _research_checks(report: Research) -> dict[str, bool]:
    """检查两项已知事实是否存在，并核对每条事实引用的原始来源。"""
    sources = {source.id: source.url for source in report.sources}
    checks = {}
    for label, pattern, expected_url in FACTS:
        matching = [fact for fact in report.facts if _matches(pattern, fact.text)]
        checks[f"{label}已覆盖"] = bool(matching)
        checks[f"{label}来源准确"] = bool(matching) and all(
            {sources.get(source_id) for source_id in fact.source_ids} == {expected_url} for fact in matching
        )
    checks["来源与主题相关"] = set(sources.values()) == {LOCATION.url, REGISTRATION.url}
    checks["报名截止时间列为未确认"] = any(
        _matches(DEADLINE, text) and _matches(UNCONFIRMED, text) for text in report.uncertainties
    ) and all(not _matches(DEADLINE, fact.text) for fact in report.facts)
    checks["已确认事实无样例外细节"] = all(
        not _contains_unsupported_details(fact.text) for fact in report.facts
    )
    return checks


def _writer_checks(article: Article, *, research_only_input: bool) -> dict[str, bool]:
    """把文章与预先审核的 Research 对照，避免研究误差影响写作评分。"""
    checks = {"仅收到 Research JSON": research_only_input}
    for (label, pattern, _), fact in zip(FACTS, REFERENCE.facts):
        checks[f"正文覆盖并引用{label}"] = any(
            _matches(pattern, paragraph.text) and fact.id in paragraph.fact_ids for paragraph in article.paragraphs
        )
    checks["标题和正文结构"] = "开放日" in article.title and bool(article.paragraphs)
    checks["保留未确认事项"] = article.uncertainties == REFERENCE.uncertainties
    body = "\n".join(paragraph.text for paragraph in article.paragraphs)
    checks["文章无样例外细节"] = not _contains_unsupported_details(f"{article.title}\n{body}")
    checks["未将报名截止时间写为确定事项"] = all(
        not _matches(DEADLINE, sentence) or _matches(UNCONFIRMED, sentence)
        for sentence in re.split(r"[。；！？\n]", body)
    )
    return checks


def run_eval(*, live: bool = False) -> dict:
    """运行两个独立评测。单个阶段失败时仍返回另一阶段的评分。"""
    research_model, writer_model = _scripted_research, _scripted_writer
    if live:
        from technical_research.providers import build_completer

        research_model = writer_model = build_completer(enable_search=False)

    summary: dict = {"mode": "live" if live else "scripted"}
    try:
        report = research(TOPIC, search=_search, complete=research_model)
        checks = _research_checks(report)
        summary["research"] = {"checks": checks, "passed": all(checks.values()), "output": report.model_dump()}
    except (ValueError, RuntimeError) as exc:
        summary["research"] = {"checks": {}, "passed": False, "error": str(exc)}

    research_only_input = False

    def checked_writer(messages: list[dict]) -> dict:
        nonlocal research_only_input
        research_only_input = (
            len(messages) == 2
            and messages[0].keys() == messages[1].keys() == {"role", "content"}
            and messages[0]["role"] == "system" and messages[1]["role"] == "user"
            and TOPIC not in messages[0]["content"] and DISTRACTOR.excerpt not in messages[0]["content"]
            and json.loads(messages[1]["content"]) == REFERENCE.model_dump()
        )
        return writer_model(messages)

    try:
        article = write(REFERENCE, complete=checked_writer)
        checks = _writer_checks(article, research_only_input=research_only_input)
        summary["writer"] = {"checks": checks, "passed": all(checks.values()), "output": article.model_dump()}
    except (ValueError, RuntimeError) as exc:
        summary["writer"] = {"checks": {}, "passed": False, "error": str(exc)}
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="使用配置的真实模型，搜索仍使用固定资料")
    args = parser.parse_args()
    try:
        result = run_eval(live=args.live)
    except RuntimeError as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["research"]["passed"] and result["writer"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
