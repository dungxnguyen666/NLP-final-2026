"""The questions of a lesson plan that carry an answer, and whether each answer has been checked."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from .schemas import AnswerVerdict, Issue, LessonPlan, ReviewResult, SolvedQuestion

_CHOICE_RE = re.compile(r"^\W*(?i:đáp án|chọn|phương án)?(?i:\s+đúng)?(?i:\s+là)?\W*([A-D])(?![\w'])(?!\s*[\\∩∪=<>])")


@dataclass(frozen=True)
class PlanQuestion:
    id: str
    field_path: str
    activity_id: str | None
    question: str
    options: tuple[str, ...]
    answer: str


def plan_questions(plan: LessonPlan) -> list[PlanQuestion]:
    """List every tiered task and exit-ticket question, with the path a repair needs."""
    questions = [
        PlanQuestion(
            f"{activity.id}.{tier.tier}", f"activities[{index}].tiers[{position}].answer",
            activity.id, tier.task, (), tier.answer,
        )
        for index, activity in enumerate(plan.activities)
        for position, tier in enumerate(activity.tiers)
    ]
    questions.extend(
        PlanQuestion(item.id, f"exit_ticket[{index}].answer", None, item.question, tuple(item.options), item.answer)
        for index, item in enumerate(plan.exit_ticket)
    )
    return questions


def stated_choice(answer: str) -> str | None:
    """Return the option letter an answer starts with, such as "B" for "B. Vì ..."."""
    match = _CHOICE_RE.match(answer.strip())
    return match[1] if match else None


def unchecked_questions(plan: LessonPlan, review: ReviewResult | None) -> list[str]:
    """Return the IDs of questions whose stored answer was not confirmed by solving the question again."""
    confirmed = {verdict.id for verdict in review.answer_checks if verdict.correct} if review is not None else set()
    return [question.id for question in plan_questions(plan) if question.id not in confirmed]


def settle_answers(
    plan: LessonPlan, review: ReviewResult, solutions: Mapping[str, SolvedQuestion] | None = None,
) -> ReviewResult:
    """Turn every answer found wrong into a blocking issue that names the field to repair.

    ``solutions`` holds results found without seeing the plan's answers, by lowercase question ID. A question
    missing there stays unchecked. For multiple choice the two letters are compared here instead of trusting
    the reviewer, who has already read the stored answer.
    """
    reviewed = {verdict.id.strip().casefold(): verdict for verdict in review.answer_checks}
    verdicts: list[AnswerVerdict] = []
    issues: list[Issue] = []
    for question in plan_questions(plan):
        key = question.id.casefold()
        verdict = reviewed.get(key)
        result = verdict.result if verdict is not None else ""
        if solutions is not None:
            solved = solutions.get(key)
            if solved is None:
                continue
            stated = stated_choice(question.answer) if question.options else None
            if stated is not None:
                found = _solved_choice(solved)
                if found is None:
                    continue
                verdict = AnswerVerdict(id=question.id, result=solved.result, correct=found == stated)
                result = f"{solved.result} ({'không có đúng một phương án đúng' if found == 'NONE' else f'phương án {found}'})"
            else:
                result = result or solved.result
        if verdict is None:
            continue
        verdicts.append(verdict.model_copy(update={"id": question.id, "result": result}))
        if not verdict.correct:
            issues.append(Issue(
                severity="critical",
                source="critic",
                code="ANSWER_INCORRECT",
                activity_id=question.activity_id,
                field_path=question.field_path,
                evidence=f"Giải lại câu {question.id} được: {result[:400] or 'kết quả khác'}. Đáp án đang ghi không khớp.",
                suggestion="Tự giải lại câu này rồi sửa đáp án; nếu đề hoặc các phương án có lỗi thì sửa cả phần đó.",
            ))
    # The finding built here carries the recomputed result, so a second one about the same answer adds nothing.
    settled_paths = {issue.field_path for issue in issues}
    kept = [issue for issue in review.issues if issue.field_path not in settled_paths]
    return review.model_copy(update={"answer_checks": verdicts, "issues": [*kept, *issues]})


def _solved_choice(solved: SolvedQuestion) -> str | None:
    choice = solved.choice.strip().upper()
    if choice == "NONE":
        return choice
    return choice[0] if re.match(r"[A-D](?!\w)", choice) else None
