"""One rule for when a lesson plan may be labelled VERIFIED, shared by the app and the benchmark."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from .answer_check import unchecked_questions
from .schemas import Issue, LessonPlan, MathVerificationResult, ReviewResult

# Not severe enough to trigger an automatic repair, but a teacher must look before the plan is used.
REVIEW_REQUIRED_CODES = frozenset({
    "ANSWER_LEAK_IN_STUDENT_TEXT",
    "MATH_TASK_SPEC_MISMATCH",
    "SCOPE_KEYWORD_WARNING",
    "STIGMATIZING_LABEL",
})


def is_blocked(hard_issues: Sequence[Issue], review: ReviewResult | None) -> bool:
    """Return True when a critical finding requires repair."""
    review_issues = review.issues if review is not None else []
    return (review is not None and review.blocking_count > 0) or any(
        issue.severity == "critical" for issue in (*hard_issues, *review_issues)
    )


def decide_review_status(
    plan: LessonPlan,
    hard_issues: Sequence[Issue],
    review: ReviewResult | None,
    math_results: Sequence[MathVerificationResult],
) -> Literal["VERIFIED", "NEEDS_REVIEW"]:
    """VERIFIED needs no blocker, no review-required finding, every answer confirmed by solving the question
    again, and at least one task recomputed by SymPy."""
    if is_blocked(hard_issues, review):
        return "NEEDS_REVIEW"
    if any(issue.code in REVIEW_REQUIRED_CODES for issue in hard_issues):
        return "NEEDS_REVIEW"
    if not any(result.status == "PASS" for result in math_results):
        return "NEEDS_REVIEW"
    if unchecked_questions(plan, review):
        return "NEEDS_REVIEW"
    return "VERIFIED"


def finding_warnings(*issue_groups: Sequence[Issue]) -> list[str]:
    """Format findings of every severity so none disappears silently from a finished plan."""
    order = {"critical": 0, "major": 1, "minor": 2}
    issues = sorted((issue for group in issue_groups for issue in group), key=lambda item: order[item.severity])
    return list(dict.fromkeys(f"{issue.code}: {issue.evidence} {issue.suggestion}" for issue in issues))


def unchecked_answers_warning(plan: LessonPlan, review: ReviewResult | None) -> list[str]:
    """Name the questions a teacher has to solve because no step confirmed their answers."""
    unchecked = unchecked_questions(plan, review)
    if not unchecked:
        return []
    return [f"ANSWER_NOT_CHECKED: Chưa kiểm lại được đáp án của {', '.join(unchecked)}. Giáo viên cần tự giải lại."]


def math_coverage_note(plan: LessonPlan, math_results: Sequence[MathVerificationResult]) -> str:
    """State exactly what SymPy recomputed, because VERIFIED does not cover every question."""
    total = sum(len(activity.tiers) for activity in plan.activities)
    if not total:
        return "SymPy chưa kiểm câu nào. Giáo viên cần tự soát toàn bộ đáp án."
    passed = sum(1 for result in math_results if result.status == "PASS")
    return (
        f"SymPy đã đối chiếu 1 câu định lượng ở {passed}/{total} tầng. "
        "Các câu còn lại và Exit Ticket cần giáo viên soát đáp án."
    )
