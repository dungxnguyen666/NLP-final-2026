"""Detect answers that leak into student-facing text and strip them from student exports.

Answer fields (``answer``, ``expected_product``, ``verification``) are never exported to students.
This module covers the remaining gap: free text written by an LLM or a teacher (hints, shared core,
task statements, exit-ticket questions) that repeats the answer.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from unicodedata import normalize

from .schemas import (
    BinomialTermSpec,
    ClassicalProbabilitySpec,
    CombinatoricsSpec,
    FiniteSetSpec,
    LessonPlan,
    MathVerificationSpec,
    NumericExpressionSpec,
    QuadraticRootsSpec,
    QuadraticVertexSpec,
    SampleStatsSpec,
    TierTask,
    _parse_rational,
)

HIDDEN_TASK_NOTE = "[Nội dung tạm ẩn. Giáo viên cần kiểm tra lại phần này trước khi phát phiếu.]"

# "Đáp án: I(2; -1)" is a leak; "Đáp án: ......", "kết quả là bao nhiêu" and "kiểm tra kết quả: thay x = 2" are not.
_EXPLICIT_ANSWER_RE = re.compile(
    r"(?<!\w)(?:đáp\s*án|đáp\s*số|lời\s*giải|kết\s*quả)"
    r"(?:\s+(?:đúng|cuối\s+cùng|cần\s+tìm|câu\s*\d+))*"
    r"\s*(?:là|:|=)\s*"
    r"(?!(?:gì|bao\s+nhiêu|mấy|nào|thay|kiểm|so|tính|ghi|viết|điền|đối\s+chiếu|có|phải|nên|chọn)(?!\w))"
    r"(?=[^\s.…_?])"
    r"(?=[^\n.…_?]{0,40}?(?:\d|\$|\\|(?<!\w)[A-D](?!\w)))",
    re.IGNORECASE | re.UNICODE,
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_BRACE_SET_RE = re.compile(r"\{([^{}]*)\}")
# A calculation without variables, such as "C(3,2)=3" or "C_9^2=9*8/2=36"; "2x+y=4" is not one.
_CALCULATION_RE = re.compile(r"(?<![\w)^+\-*/!.,])[CAP]?[\d_^(),!+\-*/.]+(?:=[CAP]?[\d_^(),!+\-*/.]+)+(?!\w)")


@dataclass(frozen=True)
class AnswerLeak:
    activity_id: str | None
    field_path: str
    excerpt: str


def _plain(text: str) -> str:
    """Drop LaTeX delimiters and unify minus signs so numbers can be matched literally."""
    value = normalize("NFC", text).replace("−", "-").replace("–", "-")
    value = re.sub(r"\\d?frac\{([^{}]+)\}\{([^{}]+)\}", r"\1/\2", value)
    value = value.replace("{,}", ",").replace(r"\{", "{").replace(r"\}", "}").replace("$", "")
    return re.sub(r"\\(?:left|right|,|;|!)", "", value)


def _number_forms(value: Fraction) -> str:
    forms = {str(value)}
    if value.denominator != 1:
        text = f"{float(value):.10f}".rstrip("0")
        if Fraction(text) == value:
            forms.update({text, text.replace(".", ",")})
    return "(?:" + "|".join(re.escape(form) for form in sorted(forms, key=len, reverse=True)) + ")"


def _has_scalar_answer(text: str, expected: Fraction, given: Sequence[Fraction]) -> bool:
    # Small integers and numbers already printed in the task are too common to prove a leak.
    if expected in given or (expected.denominator == 1 and abs(expected) < 10):
        return False
    return re.search(rf"=\s*{_number_forms(expected)}(?![\d/]|[.,]\d)", text) is not None


def _reveals_verified_answer(text: str, spec: MathVerificationSpec | None) -> bool:
    """Return True when ``text`` states the complete machine-checked answer of ``spec``."""
    if spec is None:
        return False
    plain = _plain(text)
    if isinstance(spec, QuadraticVertexSpec):
        x, y = _number_forms(_parse_rational(spec.expected_x)), _number_forms(_parse_rational(spec.expected_y))
        return re.search(rf"\(\s*{x}\s*[;,]\s*{y}\s*\)", plain) is not None
    if isinstance(spec, QuadraticRootsSpec):
        roots = {_parse_rational(root) for root in spec.expected_roots}
        return bool(roots) and all(
            re.search(rf"x(?:_\{{?\d\}}?)?\s*=\s*{_number_forms(root)}(?![\d/]|[.,]\d)", plain) for root in roots
        )
    if isinstance(spec, FiniteSetSpec):
        expected = {str(item).strip() for item in spec.expected_set}
        given_sets = [{str(item).strip() for item in items} for items in (spec.set_a, spec.set_b)]
        if not expected or expected in given_sets:
            return False
        return any(
            {part.strip() for part in re.split(r"[;,]", match.group(1)) if part.strip()} == expected
            for match in _BRACE_SET_RE.finditer(plain)
        )
    if isinstance(spec, CombinatoricsSpec):
        given = [Fraction(spec.n), *([Fraction(spec.k)] if spec.k is not None else [])]
        return _has_scalar_answer(plain, Fraction(spec.expected_value), given)
    if isinstance(spec, NumericExpressionSpec):
        return _has_scalar_answer(plain, _parse_rational(spec.expected_value), [])
    if isinstance(spec, BinomialTermSpec):
        given = [_parse_rational(spec.coeff_a), _parse_rational(spec.coeff_b), Fraction(spec.n)]
        return _has_scalar_answer(plain, _parse_rational(spec.expected_coeff), given)
    if isinstance(spec, SampleStatsSpec):
        return _has_scalar_answer(
            plain, _parse_rational(spec.expected_value), [_parse_rational(value) for value in spec.values]
        )
    if isinstance(spec, ClassicalProbabilitySpec):
        return _has_scalar_answer(plain, _parse_rational(spec.expected_probability), [])
    return False


def _leaks(text: str | None, specs: Sequence[MathVerificationSpec | None] = ()) -> bool:
    if not text or not text.strip():
        return False
    if _EXPLICIT_ANSWER_RE.search(normalize("NFC", text)):
        return True
    return any(_reveals_verified_answer(text, spec) for spec in specs)


def _worked_results(text: str | None) -> set[tuple[str, str]]:
    """Return (calculation, result) pairs that ``text`` works out, e.g. {("C(3,2)", "3")}."""
    plain = re.sub(r"\\(?:times|cdot)(?![a-z])", "*", _plain(text or "")).replace("{", "").replace("}", "")
    plain = re.sub(r"\s*([=+\-*/(),!^_])\s*", r"\1", plain)
    pairs = set()
    for match in _CALCULATION_RE.finditer(plain):
        *steps, result = (part.strip(".,") for part in match.group().split("="))
        pairs.update((step, result) for step in steps if re.search(r"[CAP!*/+^]|\d-", step))
    return pairs


def _repeats_worked_result(hint: str, tier: TierTask) -> bool:
    """Catch small results that the leak report skips. Only the student sheet uses this rule."""
    return bool(_worked_results(hint) & _worked_results(tier.answer) - _worked_results(tier.task))


def _excerpt(text: str, limit: int = 90) -> str:
    compact = " ".join(text.split())
    return compact if len(compact) <= limit else compact[: limit - 1].rstrip() + "…"


def find_answer_leaks(plan: LessonPlan) -> list[AnswerLeak]:
    """List student-facing fields that state an answer."""
    all_specs = [tier.verification for activity in plan.activities for tier in activity.tiers]
    leaks: list[AnswerLeak] = []

    def check(activity_id: str | None, path: str, text: str | None, specs=()) -> None:
        if text and _leaks(text, specs):
            leaks.append(AnswerLeak(activity_id, path, _excerpt(text)))

    check(None, "shared_core_task", plan.shared_core_task, all_specs)
    for i, activity in enumerate(plan.activities):
        specs = [tier.verification for tier in activity.tiers]
        check(activity.id, f"activities[{i}].shared_core", activity.shared_core, specs)
        for j, tier in enumerate(activity.tiers):
            base = f"activities[{i}].tiers[{j}]"
            check(activity.id, f"{base}.task", tier.task)
            for k, hint in enumerate(tier.hints):
                check(activity.id, f"{base}.hints[{k}]", hint, [tier.verification])
    if not all_specs:
        for idx, item in enumerate(plan.worksheet):
            check(None, f"worksheet[{idx}]", item)
    for idx, item in enumerate(plan.exit_ticket):
        check(None, f"exit_ticket[{idx}].question", item.question)
    return leaks


def _strip_leaks(text: str | None, specs: Sequence[MathVerificationSpec | None] = ()) -> str:
    """Remove only the sentences that state an answer, or everything if the leak spans sentences."""
    if not text or not _leaks(text, specs):
        return text or ""
    lines = []
    for line in text.split("\n"):
        kept = [part for part in _SENTENCE_SPLIT_RE.split(line) if not _leaks(part, specs)]
        if kept:
            lines.append(" ".join(kept))
    cleaned = "\n".join(lines).strip()
    return "" if _leaks(cleaned, specs) else cleaned


def student_safe_plan(plan: LessonPlan) -> LessonPlan:
    """Return a copy whose student-facing text no longer contains detected answers."""
    all_tiers = [tier for activity in plan.activities for tier in activity.tiers]
    if not find_answer_leaks(plan) and not any(
        _repeats_worked_result(hint, tier) for tier in all_tiers for hint in tier.hints
    ):
        return plan
    all_specs = [tier.verification for tier in all_tiers]
    activities = []
    for activity in plan.activities:
        specs = [tier.verification for tier in activity.tiers]
        tiers = [
            tier.model_copy(update={
                "task": _strip_leaks(tier.task) or HIDDEN_TASK_NOTE,
                "hints": [
                    hint for hint in tier.hints
                    if not _leaks(hint, [tier.verification]) and not _repeats_worked_result(hint, tier)
                ],
            })
            for tier in activity.tiers
        ]
        activities.append(activity.model_copy(update={
            "shared_core": _strip_leaks(activity.shared_core, specs) or None,
            "tiers": tiers,
        }))
    return plan.model_copy(update={
        "shared_core_task": _strip_leaks(plan.shared_core_task, all_specs) or None,
        "activities": activities,
        "worksheet": [_strip_leaks(item) or HIDDEN_TASK_NOTE for item in plan.worksheet],
        "exit_ticket": [
            item.model_copy(update={"question": _strip_leaks(item.question) or HIDDEN_TASK_NOTE})
            for item in plan.exit_ticket
        ],
    })


def student_edition(plan: LessonPlan) -> LessonPlan:
    """Return the plan as printed for students: no detected answers, and one hint on the support worksheet only.

    The teacher edition keeps every hint, to be given when a student needs it.
    """
    safe = student_safe_plan(plan)
    return safe.model_copy(update={
        "activities": [
            activity.model_copy(update={
                "tiers": [
                    tier.model_copy(update={"hints": tier.hints[:1] if tier.tier == "support" else []})
                    for tier in activity.tiers
                ],
            })
            for activity in safe.activities
        ],
    })
