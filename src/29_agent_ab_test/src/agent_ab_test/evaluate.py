"""把最终答案与任务标准、证据池逐条对照，计算成功率和引用准确性。"""

from __future__ import annotations

from statistics import mean
from urllib.parse import urlsplit

from .corpus import CorpusSearch
from .single_agent import AgentResult
from .tasks import Task, matches_any


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").removeprefix("www.").rstrip(".")
    except ValueError:
        return ""


def evaluate_result(task: Task, result: AgentResult, search: CorpusSearch) -> dict:
    """逐条检查事实覆盖、引用支持和来源可解析性。

    citation_precision 只统计命中必答事实的 claim；额外结论不进入分母，
    因此写得多但未对应必答事实的内容不会拉低精确率。
    citation_accuracy 是任务级的事实支持率，作为主指标。
    """
    claims = list(result.claims or [])
    evidence = {item.id: item for item in search.evidence}
    cited_ids = [source_id for claim in claims for source_id in claim.source_ids]
    unresolved = [source_id for source_id in cited_ids if source_id not in evidence]

    fact_results = []
    supported_facts = 0
    for fact in task.facts:
        matching = [claim for claim in claims if matches_any(claim.text, fact.answer_any)]
        supported = any(
            any(source_id in evidence and matches_any(evidence[source_id].excerpt, fact.evidence_any)
                for source_id in claim.source_ids)
            for claim in matching
        )
        covered = bool(matching)
        supported_facts += int(supported)
        fact_results.append({
            "label": fact.label,
            "covered": covered,
            "supported": supported,
            "claims": len(matching),
        })

    claim_support = []
    for claim in claims:
        matched_facts = [fact for fact in task.facts if matches_any(claim.text, fact.answer_any)]
        supported = any(
            any(source_id in evidence and matches_any(evidence[source_id].excerpt, fact.evidence_any)
                for source_id in claim.source_ids)
            for fact in matched_facts
        )
        claim_support.append({
            "text": claim.text,
            "supported": supported,
            "source_ids": claim.source_ids,
            "required": bool(matched_facts),
        })

    cited_urls = [evidence[source_id].url for source_id in cited_ids if source_id in evidence]
    official = any(
        _host(url) == domain or _host(url).endswith(f".{domain}")
        for url in cited_urls for domain in task.official_domains
    )
    total_facts = len(task.facts)
    citation_accuracy = supported_facts / total_facts if total_facts else 1.0
    # 只对“命中必答事实”的 claim 计算精确率；额外细节不参与分母，避免详细回答被误伤。
    required_claims = [item for item in claim_support if item["required"]]
    supported_required = sum(1 for item in required_claims if item["supported"])
    citation_precision = supported_required / len(required_claims) if required_claims else 0.0
    success = (
        not result.error
        and bool(claims)
        and not unresolved
        and supported_facts == total_facts
        and official
    )
    return {
        "success": success,
        "citation_accuracy": citation_accuracy,
        "citation_precision": citation_precision,
        "citation_recall": citation_accuracy,
        "fabricated_citations": len(unresolved),
        "unresolved_source_ids": unresolved,
        "official_source": official,
        "claims_total": len(claims),
        "required_claims": len(required_claims),
        "extra_claims": len(claims) - len(required_claims),
        "claims_supported": supported_required,
        "facts": fact_results,
        "claim_support": claim_support,
        "cited_urls": cited_urls,
    }


def aggregate(rows: list[dict]) -> dict:
    """聚合一个 arm 的全部任务，失败任务计入分母。"""
    if not rows:
        return {"tasks": 0}
    evaluations = [row["evaluation"] for row in rows]
    latencies = sorted(row["latency_s"] for row in rows)
    total_required = sum(item["required_claims"] for item in evaluations)
    supported_claims = sum(item["claims_supported"] for item in evaluations)
    total_facts = sum(len(item["facts"]) for item in evaluations)
    supported_facts = sum(sum(1 for fact in item["facts"] if fact["supported"]) for item in evaluations)
    count = len(rows)
    p50 = _percentile(latencies, 50)
    p95 = _percentile(latencies, 95)
    return {
        "tasks": count,
        "success_rate": sum(item["success"] for item in evaluations) / count,
        "citation_accuracy": supported_facts / total_facts if total_facts else 0.0,
        "citation_accuracy_macro": mean(item["citation_accuracy"] for item in evaluations),
        # 保留分子和分母，判定阈值可以按精确分数比较，避免 33/60 到 36/60 的浮点误差。
        "citation_supported_facts": supported_facts,
        "citation_facts_total": total_facts,
        "citation_precision": supported_claims / total_required if total_required else 0.0,
        "required_claims_total": total_required,
        "extra_claims_total": sum(item["extra_claims"] for item in evaluations),
        "latency_mean": mean(latencies),
        "latency_p50": p50,
        "latency_p95": p95,
        "cost_total": sum(row["cost_usd"] for row in rows),
        "cost_mean": mean(row["cost_usd"] for row in rows),
        "tool_calls_total": sum(row["tool_calls"] for row in rows),
        "tool_calls_mean": mean(row["tool_calls"] for row in rows),
        "invalid_tool_calls_total": sum(row["invalid_tool_calls"] for row in rows),
        "model_calls_mean": mean(row["model_calls"] for row in rows),
        "prompt_tokens_total": sum(row["prompt_tokens"] for row in rows),
        "completion_tokens_total": sum(row["completion_tokens"] for row in rows),
        "total_tokens": sum(row["prompt_tokens"] + row["completion_tokens"] for row in rows),
        "fabricated_citations_total": sum(item["fabricated_citations"] for item in evaluations),
    }


def _percentile(sorted_values: list[float], percentile: float) -> float:
    """线性插值分位数；样本为 1 时直接返回该值。"""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (len(sorted_values) - 1) * percentile / 100
    lower = int(rank)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = rank - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight
