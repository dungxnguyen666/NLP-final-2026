"""The Teaching Coach may improve how a lesson is run, but never its questions, answers or safety."""

import json

import pytest

from backend.agents import coach
from backend.agents.coach import coach_lesson_plan, polish_reviewed_plan
from backend.agents.designer import DRAFT_PROMPT, LESSON_OUTPUT_REQUIREMENTS, TEACHING_REQUIREMENTS, patch_lesson_plan
from backend.llm_client import LLMError
from backend.schemas import CurriculumSpec, Issue, LessonPlan, RetrievedContext, ReviewResult, TeachingDetails, VersionSnapshot
from tests.fixtures.mock_llm_client import FIXTURES_DIR, MockLLMClient


@pytest.fixture
def plan() -> LessonPlan:
    return LessonPlan.model_validate_json((FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8"))


def _details(**updates) -> TeachingDetails:
    return TeachingDetails(**{
        "activities": [
            {"activity_id": "practice", "teacher_action": "Chia 10 nhóm 4 em, đến nhóm hỗ trợ trước.", "student_action": " "},
            {"activity_id": "unknown", "teacher_action": "Không có hoạt động này."},
        ],
        "practice_shared_core": "Cả lớp cùng tìm đỉnh rồi chốt cách kiểm tra.",
        "support_hints": ["Nhắc lại hệ số $a$, $b$, $c$.", "Tính hoành độ đỉnh trước.", " "],
        "pivot_rules": ["Quá 5 phút chưa xong Câu 1: bỏ Câu 2.", "Xong sớm: thêm 3 phút so sánh."],
        **updates,
    })


def _coach(plan, *responses, forbidden=()):
    spec = CurriculumSpec(
        lesson_id="B16", title=plan.title, duration_min=45, buffer_min=5, forbidden_concepts=list(forbidden),
    )
    context = RetrievedContext(lesson_id="B16", current_lesson_chunks=[], background_chunks=[], allowed_lesson_ids=["B16"])
    llm = MockLLMClient(list(responses))
    return coach_lesson_plan(plan, spec, context, llm=llm), llm


def _without_directions(plan: LessonPlan) -> dict:
    data = plan.model_dump(mode="json", exclude={"pivot_rules"})
    for activity in data["activities"]:
        for field in ("teacher_action", "student_action", "shared_core"):
            activity.pop(field)
        for tier in activity["tiers"]:
            tier.pop("hints")
    return data


def test_only_teaching_directions_change(plan):
    coached, llm = _coach(plan, _details())
    before = next(activity for activity in plan.activities if activity.id == "practice")
    after = next(activity for activity in coached.activities if activity.id == "practice")
    assert after.teacher_action.startswith("Chia 10 nhóm") and after.student_action == before.student_action
    assert after.shared_core.startswith("Cả lớp")
    assert after.tiers[0].hints == ["Nhắc lại hệ số $a$, $b$, $c$.", "Tính hoành độ đỉnh trước."]
    assert [tier.hints for tier in after.tiers[1:]] == [tier.hints for tier in before.tiers[1:]]
    assert len(coached.pivot_rules) == 2
    assert _without_directions(coached) == _without_directions(plan)

    sent = json.loads(llm.calls[0].user_prompt)
    assert sum(sent["students_per_tier"].values()) == plan.profile.class_size
    assert before.tiers[0].answer not in llm.calls[0].user_prompt


def test_hints_that_give_the_result_away_are_not_used(plan):
    before = next(activity for activity in plan.activities if activity.id == "practice")
    leaking = _details(support_hints=["Đáp án: đỉnh $I(2; -1)$.", "Tính hoành độ đỉnh trước."])
    coached, _ = _coach(plan, leaking)
    after = next(activity for activity in coached.activities if activity.id == "practice")
    assert after.tiers == before.tiers
    assert after.teacher_action.startswith("Chia 10 nhóm")


def test_directions_beyond_the_lesson_are_not_used(plan):
    """Seen on B15: the coach explained an increasing function with a positive derivative (grade 11)."""
    before = next(activity for activity in plan.activities if activity.id == "practice")
    details = _details(
        practice_shared_core="Cả lớp chốt: hàm tăng khi đạo hàm dương.",
        pivot_rules=["Xong sớm: giới thiệu đạo hàm.", "Quá 5 phút: bỏ Câu 2."],
    )
    coached, llm = _coach(plan, details, forbidden=["đạo hàm"])
    after = next(activity for activity in coached.activities if activity.id == "practice")
    assert after.shared_core == before.shared_core and coached.pivot_rules == plan.pivot_rules
    assert after.teacher_action.startswith("Chia 10 nhóm") and after.tiers[0].hints != before.tiers[0].hints
    assert json.loads(llm.calls[0].user_prompt)["forbidden_concepts"] == ["đạo hàm"]


def test_the_chosen_version_is_finished_with_the_reviewer_remarks_and_keeps_its_questions(plan):
    spec = CurriculumSpec(lesson_id="B16", title=plan.title, duration_min=45, buffer_min=5)
    context = RetrievedContext(lesson_id="B16", current_lesson_chunks=[], background_chunks=[], allowed_lesson_ids=["B16"])
    notes = dict.fromkeys(("support", "standard", "extension", "teacher"), "OK")

    def finish(drafted, *issues):
        review = ReviewResult(passed=True, perspective_notes=notes, issues=list(issues))
        snapshot = VersionSnapshot(version=1, plan=plan, hard_issues=[], review=review)
        llm = MockLLMClient([_details(activities=[
            {"activity_id": plan.activities[0].id, "shared_core": "Cả lớp cùng nhắc lại dạng hàm số."},
        ])])
        return snapshot, polish_reviewed_plan(snapshot, spec, context, drafted=drafted, llm=llm), llm

    about_answer = Issue(severity="minor", code="X", field_path="answer", evidence="Dài.", suggestion="Rút gọn.")
    snapshot, finished, llm = finish(plan, about_answer)
    assert finished is snapshot and not llm.calls

    vague = Issue(severity="minor", code="Y", field_path="pivot_rules", evidence="Chung chung.", suggestion="Nêu số phút.")
    snapshot, finished, llm = finish(plan, about_answer, vague)
    assert json.loads(llm.calls[0].user_prompt)["review_findings"] == ["Chung chung. Nêu số phút."]
    assert finished.plan.activities[0].shared_core.startswith("Cả lớp cùng nhắc")
    assert _without_directions(finished.plan) == _without_directions(plan) and finished.review == snapshot.review

    activities = [
        activity.model_copy(update={"tiers": [tier.model_copy(update={"task": "Đề cũ."}) for tier in activity.tiers]})
        for activity in plan.activities
    ]
    assert finish(plan.model_copy(update={"activities": activities}))[2].calls


def test_the_draft_is_kept_when_coaching_fails_or_adds_a_blocking_finding(plan, monkeypatch):
    assert _coach(plan, _details(activities=[], practice_shared_core="", support_hints=[], pivot_rules=[]))[0] is plan

    def blocking(candidate, *_):
        changed = candidate.pivot_rules != plan.pivot_rules
        return [Issue(severity="critical", code="X", evidence="e", suggestion="s")] if changed else []

    monkeypatch.setattr(coach.validators, "run_validators", blocking)
    assert _coach(plan, _details())[0] is plan

    def unavailable(*args, **kwargs):
        raise LLMError("api_error")

    monkeypatch.setattr(coach, "complete", unavailable)
    assert _coach(plan)[0] is plan


def test_teaching_requirements_are_shared_with_every_baseline():
    assert TEACHING_REQUIREMENTS in LESSON_OUTPUT_REQUIREMENTS and TEACHING_REQUIREMENTS in DRAFT_PROMPT
    assert TEACHING_REQUIREMENTS in coach.COACH_PROMPT


def test_a_repair_that_also_rewrites_hints_keeps_the_fix(plan):
    """Seen on B15: a correct repair was refused twice because the model also touched the hints."""
    practice = next(activity for activity in plan.activities if activity.id == "practice")
    issue = Issue(
        severity="critical", code="ANSWER_INCORRECT", activity_id="practice",
        field_path="activities[2].tiers[2].answer", evidence="Sai.", suggestion="Sửa.",
    )
    review = ReviewResult(
        passed=False, blocking_count=1,
        perspective_notes=dict.fromkeys(("support", "standard", "extension", "teacher"), "OK"),
    )
    reply = {"patches": [{"activity_id": "practice", "tiers": [
        {"tier": "extension", "answer": "Lời giải đã sửa.", "hints": ["Gợi ý ngoài yêu cầu."]},
    ]}]}
    patch = patch_lesson_plan(plan, review, [issue], llm=MockLLMClient([reply]))
    extension = patch.patches[0].tiers[2]
    assert extension.answer == "Lời giải đã sửa." and extension.hints == practice.tiers[2].hints
