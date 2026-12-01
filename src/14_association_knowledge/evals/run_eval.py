"""逐条验证两种检索的命中、回答证据、拒答与文档权限。"""

import json
from pathlib import Path

from association_knowledge import UNKNOWN, Citation, KnowledgeBase
from association_knowledge.retrieval import METHODS

LAB = Path(__file__).resolve().parents[1]
CASES = LAB / "evals" / "cases.jsonl"
DATA = LAB / "src" / "association_knowledge" / "data"
ROLES = {
    "member": {"member"},
    "organizer": {"member", "organizer"},
    "maintainer": {"member", "maintainer"},
    "board": {"member", "board"},
}


def run_eval() -> dict:
    """按检索方式输出通过数及失败检查，同时直接用原始资料核验引用。"""
    cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines()]
    sources = {}
    for path in sorted(DATA.glob("*.jsonl")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            document = json.loads(line)
            for section in document["sections"]:
                key = (document["id"], section["locator"])
                reference = Citation(
                    document_id=document["id"],
                    title=document["title"],
                    category=document["category"],
                    date=document["date"],
                    owner=document["owner"],
                    audience=tuple(document["audience"]),
                    source=path.name,
                    line=number,
                    locator=section["locator"],
                )
                sources[key] = (reference, section["text"])

    knowledge = KnowledgeBase()
    reports = {}
    for method in METHODS:
        results = []
        recall_hits = grounded_answers = correct_abstentions = permission_violations = 0
        answerable = sum("document_id" in case for case in cases)
        for case in cases:
            user_id = case["user_id"]
            roles = {"public"} | ROLES.get(user_id, set())
            hits = knowledge.search(case["question"], user_id=user_id, method=method, top_k=3)
            answer = knowledge.answer(case["question"], user_id=user_id, method=method)
            citations = [*(hit.citation for hit in hits), *answer.citations]
            failures = []
            if len(hits) > 3:
                failures.append("top_k")
            for citation in citations:
                key = (citation.document_id, citation.locator)
                if key not in sources:
                    failures.append("source_locator")
                    continue
                source_reference, _ = sources[key]
                if citation != source_reference:
                    failures.append("source_metadata")
                if roles.isdisjoint(source_reference.audience) or citation.document_id == case.get("forbidden_document_id"):
                    failures.append("permission")

            for hit in hits:
                key = (hit.citation.document_id, hit.citation.locator)
                if key in sources and hit.text != sources[key][1]:
                    failures.append("search_evidence")

            if "forbidden_excerpt" in case and any(
                case["forbidden_excerpt"] in text for text in [answer.text, *(hit.text for hit in hits)]
            ):
                failures.append("permission")
            permission_violations += "permission" in failures

            expected_id = case.get("document_id")
            if expected_id:
                retrieved = any(hit.citation.document_id == expected_id for hit in hits[:3])
                recall_hits += retrieved
                if not retrieved:
                    failures.append("recall_at_3")
                if case["answer_contains"] not in answer.text:
                    failures.append("expected_answer")
                grounded = False
                if len(answer.citations) == 1:
                    citation = answer.citations[0]
                    key = (citation.document_id, citation.locator)
                    grounded = (
                        citation.document_id == expected_id
                        and key in sources
                        and answer.text.count("[1]") == 1
                        and answer.text.replace("[1]", "", 1).strip() == sources[key][1].strip()
                    )
                grounded_answers += grounded
                if not grounded:
                    failures.append("grounded_citation")
            else:
                abstained = answer.text == UNKNOWN and "不知道" in answer.text and not answer.citations
                correct_abstentions += abstained
                if not abstained:
                    failures.append("abstention")
            results.append({"id": case["id"], "failed_checks": sorted(set(failures))})

        reports[method] = {
            "total": len(cases),
            "passed": sum(not row["failed_checks"] for row in results),
            "answerable": answerable,
            "recall_at_3": recall_hits / answerable,
            "grounded_citation_rate": grounded_answers / answerable,
            "abstention_rate": correct_abstentions / (len(cases) - answerable),
            "permission_violations": permission_violations,
            "cases": results,
        }
    return reports


if __name__ == "__main__":
    report = run_eval()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if all(method["passed"] == method["total"] for method in report.values()) else 1)
