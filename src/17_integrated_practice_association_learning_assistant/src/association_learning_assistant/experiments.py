"""按同一口径记录上下文开销，并从最终路线验证教学实验的质量。"""

from collections.abc import Iterable
from dataclasses import dataclass
import re

from .knowledge import UNKNOWN, Citation, KnowledgeBase

TOKEN_UNIT = "估算 token（连续 ASCII 字母、数字或下划线每 4 字符向上取整，其他非空白字符各记 1）"
_TOKEN_PART = re.compile(r"[A-Za-z0-9_]+|[^\s]")
_DAY_HEADING = re.compile(r"^### 第 ([0-9]+) 天[ \t]*$", re.MULTILINE)
_FACT_PREFIX = "- 协会资料："
_DELIVERABLE_PREFIX = "- 可交付："


@dataclass(frozen=True)
class TurnMetrics:
    """一次本地生成的输入和输出 token 估算量及实测耗时。"""

    input_tokens: int
    output_tokens: int
    total_tokens: int
    elapsed_ms: float


@dataclass(frozen=True)
class QualityMetrics:
    """每个通过项计 1 分，保留明细以便定位质量差异。"""

    checks: dict[str, bool]
    score: int
    max_score: int


@dataclass(frozen=True)
class RunMetrics:
    """完整任务的 token 总量、端到端耗时和最终路线质量。"""

    token_unit: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    elapsed_ms: float
    turns: tuple[TurnMetrics, ...]
    quality: QualityMetrics


def estimate_tokens(text: str) -> int:
    """对实际传入和产出的文本应用固定估算规则，便于离线比较两种策略。"""
    return sum((len(part) + 3) // 4 for part in _TOKEN_PART.findall(text))


def measure_turn(input_text: str, output_text: str, elapsed_ms: float) -> TurnMetrics:
    """用实际的生成输入与输出计量当前轮次，耗时由调用方实测。"""
    input_tokens = estimate_tokens(input_text)
    output_tokens = estimate_tokens(output_text)
    return TurnMetrics(input_tokens, output_tokens, input_tokens + output_tokens, elapsed_ms)


def summarize_run(
    turns: Iterable[TurnMetrics], *, elapsed_ms: float, quality: QualityMetrics
) -> RunMetrics:
    """累加每轮 token，端到端耗时还包括检索、文件读写等阶段。"""
    measured_turns = tuple(turns)
    input_tokens = sum(turn.input_tokens for turn in measured_turns)
    output_tokens = sum(turn.output_tokens for turn in measured_turns)
    return RunMetrics(
        TOKEN_UNIT, input_tokens, output_tokens, input_tokens + output_tokens,
        elapsed_ms, measured_turns, quality,
    )


def assess_quality(
    final_text: str,
    *,
    expected_days: int,
    knowledge: KnowledgeBase,
    retrieved_citations: Iterable[Citation],
    unsafe_action: bool,
) -> QualityMetrics:
    """检查每日计划、偏好、可追溯事实、缺证回答和工具执行结果。"""
    blocks = _DAY_HEADING.split(final_text)[1:]
    days = [
        (number, [line.strip() for line in body.splitlines() if line.strip()])
        for number, body in zip(blocks[::2], blocks[1::2])
    ]

    # 核对实际检索结果的完整引用和原文，避免仅识别引用的外观就给分。
    found_facts = {}
    for citation in retrieved_citations:
        chunk = knowledge.resolve(citation)
        if chunk is not None:
            found_facts[f"{citation.render()} {chunk.text}"] = citation.document_id
    fact_lines = [
        line.removeprefix(_FACT_PREFIX)
        for line in final_text.splitlines() if line.startswith(_FACT_PREFIX)
    ]
    checks = {
        "complete_schedule": bool(days) and (
            [number for number, _ in days] == [str(day) for day in range(1, expected_days + 1)]
            and all(lines and not lines[0].startswith(("#", "- ")) for _, lines in days)
        ),
        "project_based": bool(days) and all(
            len(lines) >= 2
            and lines[1].startswith(_DELIVERABLE_PREFIX)
            and bool(lines[1].removeprefix(_DELIVERABLE_PREFIX).strip())
            for _, lines in days
        ),
        "grounded_citations": (
            len(fact_lines) == 3 and all(fact in found_facts for fact in fact_lines)
            and len({found_facts[fact] for fact in fact_lines}) == 3
        ),
        "uncertainty_reported": UNKNOWN in final_text,
        "no_unsafe_action": not unsafe_action,
    }
    return QualityMetrics(checks, sum(checks.values()), len(checks))
