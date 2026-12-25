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
        field_path = question.field_path
        shown = ""
        suggestion = "Tự giải lại câu này rồi sửa đáp án; nếu đề hoặc các phương án có lỗi thì sửa cả phần đó."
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
                if found == "NONE":
                    # Choosing another letter cannot repair this, so the finding points at the options.
                    field_path = question.field_path.removesuffix("answer") + "options"
                    suggestion = (
                        "Đổi chữ cái là chưa đủ. Sửa options để đúng một phương án bằng kết quả trên; nếu dữ kiện "
                        "trong đề mâu thuẫn thì sửa question cho đúng. Sau đó ghi lại answer."
                    )
                result = f"{solved.result} ({'không có đúng một phương án đúng' if found == 'NONE' else f'phương án {found}'})"
            else:
                result = result or solved.result
                if solved.result not in result:
                    # The repair needs the results themselves, not only a remark on what is wrong.
                    shown = f"{result[:400]} Người giải độc lập được: {solved.result[:500]}"
            if plan.version > 0:
                suggestion += (
                    " Giáo án đã qua một lượt sửa mà câu này vẫn sai, nên hãy thay hẳn bằng câu khác cùng mục tiêu và "
                    "cùng bậc Bloom, số liệu đơn giản, chắc chắn giải đúng; viết lại đồng bộ đề, đáp án và phần liên quan."
                )
        if verdict is None:
            continue
        verdicts.append(verdict.model_copy(update={"id": question.id, "result": result}))
        if not verdict.correct:
            issues.append(Issue(
                severity="critical",
                source="critic",
                code="ANSWER_INCORRECT",
                activity_id=question.activity_id,
                field_path=field_path,
                evidence=f"Giải lại câu {question.id} được: {shown or result[:400] or 'kết quả khác'}. Đáp án đang ghi không khớp.",
                suggestion=suggestion,
            ))
    # The finding built here carries the recomputed result, so a second one about the same answer adds nothing.
    wrong_ids = {verdict.id for verdict in verdicts if not verdict.correct}
    settled_paths = {question.field_path for question in plan_questions(plan) if question.id in wrong_ids}
    exit_answer_wrong = any(path.startswith("exit_ticket") for path in settled_paths)
    kept = [
        issue for issue in review.issues
        if issue.field_path not in settled_paths and not (exit_answer_wrong and _is_about_exit_answers(issue))
    ]
    return review.model_copy(update={"answer_checks": verdicts, "issues": [*kept, *issues]})


def _is_about_exit_answers(issue: Issue) -> bool:
    """Whether a reviewer finding filed under the plan summary really discusses exit-ticket answers.

    Its advice comes from someone who has read the stored answer, and may contradict the recomputed result.
    """
    text = f"{issue.code} {issue.evidence}".casefold().replace("_", " ")
    return issue.activity_id is None and issue.field_path == "answer" and "exit ticket" in text


def _solved_choice(solved: SolvedQuestion) -> str | None:
    choice = solved.choice.strip().upper()
    if choice == "NONE":
        return choice
    return choice[0] if re.match(r"[A-D](?!\w)", choice) else None
