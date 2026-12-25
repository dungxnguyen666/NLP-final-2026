"""Wrong answers must be found, repaired in place, and never hidden behind the VERIFIED label."""

import json

import pytest

from backend.agents import critic
from backend.agents.critic import review_lesson_plan
from backend.agents.designer import patch_lesson_plan
from backend.answer_check import plan_questions, stated_choice, unchecked_questions
from backend.arithmetic_check import find_wrong_equalities
from backend.llm_client import LLMError
from backend.patching import merge_allowed_fields
from backend.schemas import (
    ActivityPatch,
    AnswerComparison,
    BloomAssessmentItem,
    CurriculumSpec,
    IndependentSolutions,
    Issue,
    LessonPlan,
    PlanPatch,
    RetrievedContext,
    ReviewResult,
    TextbookChunk,
)
from backend.validators import run_validators
from tests.fixtures.mock_llm_client import FIXTURES_DIR, MockLLMClient, confirmed_answers, matching_solutions


@pytest.fixture
def plan() -> LessonPlan:
    base = LessonPlan.model_validate_json((FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8"))
    return base.model_copy(update={"exit_ticket": [
        BloomAssessmentItem(
            id=f"ET{number}", bloom_level=level, question=f"Câu {number}: hệ số của $x^2$ là?",
            options=["A. 90", "B. 270", "C. 30", "D. 15"], answer=answer,
        )
        for number, level, answer in ((1, "remember", "B. Vì $10 \\cdot 27 = 270$."), (2, "apply", "A. 90"))
    ]})


def _review(plan, **updates) -> ReviewResult:
    return ReviewResult(**{
        "answer_checks": confirmed_answers(plan), "passed": True, "quality_score": 90,
        "perspective_notes": dict.fromkeys(("support", "standard", "extension", "teacher"), "Đã đọc."), **updates,
    })


def _solutions(plan, **changes) -> IndependentSolutions:
    solved = matching_solutions(plan)
    return IndependentSolutions(solutions=[
        item.model_copy(update=changes.get(item.id, {})) for item in solved.solutions
    ])


def _run_critic(plan, *responses, hard_issues=()):
    spec = CurriculumSpec(lesson_id="B16", title=plan.title, duration_min=45, buffer_min=5)
    context = RetrievedContext(lesson_id="B16", current_lesson_chunks=[], background_chunks=[], allowed_lesson_ids=["B16"])
    llm = MockLLMClient(list(responses))
    return review_lesson_plan(plan, spec, context, hard_issues, llm=llm), llm


# --- Arithmetic without an LLM ----------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "$\\bar{x}=\\frac{73}{10}=7.4$",
    "$\\frac{4+4+4+4+4+20}{6}=7,33$",
    "$C_6^2 \\cdot C_4^1 + C_6^1 \\cdot C_4^2 = 90$",
    "$3 \\cdot 2 + 2 \\cdot 1 = 10 > 6$",
    "$30 - 25 = 7$ học sinh",
    "$5! = 100$",
    "$\\sqrt{16} = 5$",
])
def test_wrong_equalities_are_found(text):
    assert len(find_wrong_equalities(text)) == 1


@pytest.mark.parametrize("text", [
    "$\\frac{73}{10}=7.3$", "$\\frac{73}{10}=7,3$", "$\\frac{40}{6} \\approx 6.67$", "$\\frac{40}{6} = 6.67$",
    "$C_5^2 = C_5^3 = 10$", "$\\sqrt{5.2} \\approx 2.28$", "$x = 2 \\Rightarrow 2 \\cdot 2 = 4$", "$10 \\cdot 100 = 1.000$",
    "$P_5^3 = 60$",  # P with an upper index is not the usual notation, so its meaning is not guessed
    "$x_1 = 1, 3$", "$f(2) = 4 - 8 + 3 = -1$", "$|A \\cup B| = 5 + 4 - 2 = 7$", "$\\frac{1}{0} = 3$",
    "Mệnh đề $2 + 2 = 5$ là mệnh đề sai.",  # quoted on purpose
    "Không có công thức nào.", "$2^{999999} = 5$", "",
])
def test_correct_or_unreadable_text_is_not_reported(text):
    assert find_wrong_equalities(text) == []


@pytest.mark.parametrize("text", ["Kiểm tra: $P(2) = 3*4-8-1$.", "$R(6) = 5\\times6+20$", "$P\\left(3\\right) = 7$", "$A(3) = 10$"])
def test_the_value_of_a_function_is_not_a_factorial_or_a_root(text):
    """Seen on B18: P(2) was read as 2!, and both repairs were spent on an error that did not exist."""
    assert find_wrong_equalities(text) == []
    assert len(find_wrong_equalities("$C(5,2) = 11$, $A(5,2) = 21$, $P_3 = 7$")) == 3


def test_validator_points_at_the_field_with_the_wrong_calculation(plan):
    item = plan.exit_ticket[0].model_copy(update={"answer": "B. Vì $10 \\cdot 27 = 280$."})
    flawed = plan.model_copy(update={"exit_ticket": [item, plan.exit_ticket[1]], "answer": "Kết quả $6 \\cdot 4 = 25$."})
    assert not [issue for issue in run_validators(plan) if issue.code == "ARITHMETIC_ERROR"]
    found = [issue for issue in run_validators(flawed) if issue.code == "ARITHMETIC_ERROR"]
    assert [(issue.field_path, issue.severity) for issue in found] == [
        ("exit_ticket[0].answer", "critical"), ("answer", "critical"),
    ]
    assert "= 270" in found[0].evidence


# --- Solving again without seeing the answers ---------------------------------------------------------


@pytest.mark.parametrize(("answer", "choice"), [
    ("B", "B"), ("B. Vì a > 0", "B"), ("C: 270", "C"), ("Đáp án đúng là D.", "D"), ("**A**. x", "A"), ("$C$", "C"),
    ("A ∩ B = {1}", None), ("a > 0 nên", None), ("Bề lõm quay lên", None), ("270", None),
])
def test_option_letter_is_read_from_the_answer(answer, choice):
    assert stated_choice(answer) == choice


def test_solver_never_sees_the_stored_answers(plan):
    _, llm = _run_critic(plan, _solutions(plan), _review(plan))
    solving, comparing, reviewing = llm.calls
    assert [call.operation for call in llm.calls] == ["answer_check", "answer_compare", "lesson_review"]
    sent = json.loads(solving.user_prompt)["questions"]
    assert [question["id"] for question in sent] == [question.id for question in plan_questions(plan)]
    assert all(set(question) <= {"id", "question", "options"} for question in sent)
    assert "10 \\cdot 27" not in solving.user_prompt
    # Option letters are compared in code, so only the open answers go to the comparison.
    compared = json.loads(comparing.user_prompt)["questions"]
    assert [question["id"] for question in compared] == [q.id for q in plan_questions(plan) if not q.options]
    assert all(question["answer"] and question["other_solution"] for question in compared)
    assert len(json.loads(reviewing.user_prompt)["answer_checks"]) == len(sent)


def test_a_different_option_blocks_the_plan_even_when_the_reviewer_agrees(plan):
    result, _ = _run_critic(plan, _solutions(plan, ET2={"choice": "B", "result": "270"}), _review(plan))
    issue, = result.issues
    assert (issue.code, issue.severity, issue.field_path) == ("ANSWER_INCORRECT", "critical", "exit_ticket[1].answer")
    assert "270" in issue.evidence
    assert result.blocking_count == 1 and not result.passed
    assert unchecked_questions(plan, result) == ["ET2"]

    # A weaker finding of the reviewer about the same answer is replaced, not shown twice.
    weaker = Issue(severity="major", code="MISMATCH", field_path="exit_ticket[1].answer", evidence="e", suggestion="s")
    merged, _ = _run_critic(plan, _solutions(plan, ET2={"choice": "B"}), _review(plan, issues=[weaker]))
    assert [item.code for item in merged.issues] == ["ANSWER_INCORRECT"]

    no_option, _ = _run_critic(plan, _solutions(plan, ET1={"choice": "NONE"}), _review(plan))
    assert [item.field_path for item in no_option.issues] == ["exit_ticket[0].options"]


def test_reviewer_advice_that_contradicts_the_recomputed_exit_answer_is_dropped(plan):
    """Seen in a live run on B25: the reviewer advised another wrong option and the repair followed it."""
    def finding(**updates):
        return Issue(**{
            "severity": "major", "code": "EXIT_TICKET_ANSWER_INCONSISTENT", "field_path": "answer",
            "evidence": "Đáp án là 6.", "suggestion": "Chọn A.", **updates,
        })

    unrelated = finding(code="SUMMARY_IS_META", evidence="Chỉ ghi xem ở trên.")
    in_activity = finding(activity_id="practice", field_path="activities[2].tiers[0].hints")
    review = _review(plan, issues=[finding(), unrelated, in_activity])
    wrong, _ = _run_critic(plan, _solutions(plan, ET1={"choice": "NONE", "result": "54"}), review)
    assert [issue.code for issue in wrong.issues] == [unrelated.code, in_activity.code, "ANSWER_INCORRECT"]
    right, _ = _run_critic(plan, _solutions(plan), review)
    assert len(right.issues) == 3


def test_a_review_that_is_too_large_is_retried_with_shorter_excerpts(plan):
    chunk = TextbookChunk.model_validate_json(
        (FIXTURES_DIR / "mock_chunks.jsonl").read_text(encoding="utf-8").splitlines()[0]
    ).model_copy(update={"lesson_id": "B16", "content_md": "Định lí " * 100})
    context = RetrievedContext(
        lesson_id="B16", current_lesson_chunks=[chunk], background_chunks=[], allowed_lesson_ids=["B16"],
    )
    spec = CurriculumSpec(
        lesson_id="B16", title=plan.title, duration_min=45, buffer_min=5, allowed_chunk_ids=[chunk.chunk_id],
    )
    llm = MockLLMClient([_solutions(plan), LLMError("api_error", status_code=413), _review(plan)])
    assert review_lesson_plan(plan, spec, context, [], llm=llm).passed
    first, second = [len(call.user_prompt) for call in llm.calls if call.operation == "lesson_review"]
    assert second < first


def test_reviewer_findings_copied_from_the_validators_are_dropped(plan):
    hard = Issue(severity="critical", code="ARITHMETIC_ERROR", field_path="answer", evidence="e", suggestion="s")
    copied = hard.model_copy(update={"source": "critic", "evidence": "Chép lại."})
    result, _ = _run_critic(plan, _solutions(plan), _review(plan, issues=[copied]), hard_issues=[hard])
    assert result.issues == [] and result.blocking_count == 1 and not result.passed


def test_comparison_decides_on_open_answers_whatever_the_reviewer_says(plan):
    """Seen in a live run on B17: the reviewer of the whole plan confirmed a wrong sign table."""
    checks = confirmed_answers(plan)
    checks[0] = checks[0].model_copy(update={"correct": False, "result": "Đỉnh $I(2; -1)$", "id": checks[0].id.upper()})
    result, _ = _run_critic(plan, _solutions(plan), AnswerComparison(answer_checks=checks), _review(plan))
    issue, = result.issues
    assert issue.activity_id == "practice" and issue.field_path == "activities[2].tiers[0].answer"
    assert "Đỉnh $I(2; -1)$" in issue.evidence


def test_a_repair_is_told_the_right_result_and_replaces_a_question_that_stays_wrong(plan):
    """Seen on B01: the comparison only said that the truth values were wrong, so two repairs guessed again."""
    task = next(question for question in plan_questions(plan) if not question.options)
    solutions = _solutions(plan, **{task.id: {"result": "Câu 1: đỉnh $I(5; -7)$."}})
    remark = AnswerComparison(answer_checks=[{"id": task.id, "result": "Tọa độ đỉnh chưa đúng.", "correct": False}])
    for version, replaced in ((0, False), (1, True)):
        candidate = plan.model_copy(update={"version": version})
        review, _ = _run_critic(candidate, solutions, remark, _review(candidate, answer_checks=[]))
        issue = next(issue for issue in review.issues if issue.field_path == task.field_path)
        assert "Tọa độ đỉnh chưa đúng." in issue.evidence and "$I(5; -7)$" in issue.evidence
        assert ("thay hẳn bằng câu khác" in issue.suggestion) is replaced


def test_an_answer_in_a_teacher_only_field_is_not_a_leak(plan):
    """Seen on B17: three such findings used up a whole repair round."""
    def finding(code, path, evidence):
        return Issue(severity="critical", source="critic", code=code, field_path=path, evidence=evidence, suggestion="Xóa.")

    kept = [
        finding("ANSWER_LEAK", "activities[2].tiers[0].hints[0]", "Gợi ý lộ đáp án."),
        finding("TIER_ANSWER_INCOMPLETE", "tiers[1].answer", "Thiếu ý thứ hai."),
    ]
    false = [
        finding("ANSWER_LEAK_IN_SUPPORT_TIER", "tiers[0].answer", "Trường answer chứa lời giải."),
        finding("EXIT_TICKET", "exit_ticket[0].answer", "Học sinh có thể nhìn thấy đáp án."),
    ]
    review, _ = _run_critic(
        plan, _solutions(plan), AnswerComparison(answer_checks=confirmed_answers(plan)), _review(plan, issues=[*kept, *false]),
    )
    assert [issue.code for issue in review.issues] == [issue.code for issue in kept] and review.blocking_count == 2


def test_answers_stay_unchecked_when_the_solver_fails_or_skips_them(plan, monkeypatch):
    every_id = [question.id for question in plan_questions(plan)]

    def unavailable(*args, **kwargs):
        raise LLMError("api_error")

    with monkeypatch.context() as patched:
        patched.setattr(critic, "solve_questions", unavailable)
        failed, _ = _run_critic(plan, _review(plan))
    assert failed.passed and unchecked_questions(plan, failed) == every_id

    with monkeypatch.context() as patched:
        patched.setattr(critic, "compare_answers", unavailable)
        failed, _ = _run_critic(plan, _solutions(plan), _review(plan))
    assert failed.passed and unchecked_questions(plan, failed) == [q.id for q in plan_questions(plan) if not q.options]

    skipped = IndependentSolutions(solutions=_solutions(plan, ET1={"choice": ""}).solutions[:-1])
    partial, _ = _run_critic(plan, skipped, _review(plan))
    assert partial.passed and unchecked_questions(plan, partial) == ["ET1", "ET2"]
    assert unchecked_questions(plan, _run_critic(plan, _solutions(plan), _review(plan))[0]) == []


# --- Repairing one exit-ticket question -----------------------------------------------------------------


def _exit_issue(path="exit_ticket[1].answer", **updates) -> Issue:
    return Issue(**{
        "severity": "critical", "code": "ANSWER_INCORRECT", "field_path": path, "evidence": "Sai.", "suggestion": "Sửa.",
        **updates,
    })


@pytest.mark.parametrize("path", ["exit_ticket[1].answer", "exit_ticket[ET2]", "exit_ticket[1].options[0]"])
def test_one_exit_question_is_repaired_without_touching_the_rest(plan, path):
    llm = MockLLMClient([{
        "exit_ticket": [{"id": "ET2", "answer": "B. 270"}, {"id": "ET1", "answer": "C. 30"}],
        "answer": "Tóm tắt mới.",
    }])
    patch = patch_lesson_plan(plan, _review(plan), [_exit_issue(path, activity_id="review")], llm=llm)
    repaired = merge_allowed_fields(plan, patch)

    assert not patch.requires_replan
    assert [item.answer for item in repaired.exit_ticket] == [plan.exit_ticket[0].answer, "B. 270"]
    assert repaired.exit_ticket[1].options == plan.exit_ticket[1].options
    assert repaired.answer == "Tóm tắt mới."
    assert repaired.activities == plan.activities and repaired.parent_id == plan.id
    sent = json.loads(llm.calls[0].user_prompt)
    assert [item["id"] for item in sent["target_exit_ticket"]] == ["ET2"]
    assert sent["answer_summary"] == plan.answer and sent["target_activities"] == []


def test_incomplete_options_are_refused_and_asked_for_again(plan):
    broken = {"exit_ticket": [{"id": "ET2", "options": ["B. 271"]}]}
    fixed = {"exit_ticket": [{"id": "ET2", "options": ["A. 1", "B. 2", "C. 3", "D. 4"], "answer": "C. 3"}]}
    llm = MockLLMClient([broken, fixed])
    patch = patch_lesson_plan(plan, _review(plan), [_exit_issue()], llm=llm)
    assert patch.exit_ticket[0].answer == "C. 3" and len(llm.calls) == 2
    with pytest.raises(ValueError, match="đủ mọi phương án"):
        patch_lesson_plan(plan, _review(plan), [_exit_issue()], llm=MockLLMClient([broken, broken]))


def test_question_without_a_right_option_cannot_be_fixed_by_another_letter(plan):
    """Seen in a live run on B17: the repair only moved the answer from one wrong option to another."""
    issue = _exit_issue("exit_ticket[1].options")
    letter_only = {"exit_ticket": [{"id": "ET2", "answer": "D. 15"}]}
    fixed = {"exit_ticket": [{"id": "ET2", "options": ["A. 90", "B. 271", "C. 30", "D. 270"], "answer": "D. 270"}]}
    llm = MockLLMClient([letter_only, fixed])
    patch = patch_lesson_plan(plan, _review(plan), [issue], llm=llm)
    assert patch.exit_ticket[0].options[3] == "D. 270"
    told = json.loads(llm.calls[1].user_prompt)["fix_previous_errors"]
    assert "ET2" in told and "options mới" in told
    with pytest.raises(ValueError, match="không có phương án nào đúng"):
        patch_lesson_plan(plan, _review(plan), [issue], llm=MockLLMClient([letter_only, letter_only]))


def test_a_concrete_fix_wins_over_a_replan_request(plan):
    reply = {"requires_replan": True, "exit_ticket": [{"id": "ET2", "answer": "B. 270"}]}
    patch = patch_lesson_plan(plan, _review(plan), [_exit_issue()], llm=MockLLMClient([reply]))
    assert not patch.requires_replan and patch.exit_ticket[0].answer == "B. 270"


@pytest.mark.parametrize("path", ["exit_ticket[9].answer", "exit_ticket[0].source_chunk_ids"])
def test_exit_ticket_findings_without_a_repairable_field_need_a_new_draft(plan, path):
    assert patch_lesson_plan(plan, _review(plan), [_exit_issue(path)], llm=MockLLMClient()).requires_replan


def test_activity_repair_may_not_smuggle_in_exit_ticket_changes(plan):
    reply = {
        "patches": [{"activity_id": "warmup", "minutes": 4}],
        "exit_ticket": [{"id": "ET1", "answer": "D. 15"}], "answer": "Đổi luôn tóm tắt.",
    }
    issue = _exit_issue("activities[0].minutes", code="TIME", activity_id="warmup")
    patch = patch_lesson_plan(plan, _review(plan), [issue], llm=MockLLMClient([reply]))
    assert patch.exit_ticket is None and patch.answer is None
    assert patch.patches == [ActivityPatch(activity_id="warmup", minutes=4)]


def test_merge_refuses_unknown_or_repeated_exit_questions(plan):
    item = plan.exit_ticket[0]
    for items in ([item.model_copy(update={"id": "ET9"})], [item, item]):
        with pytest.raises(ValueError):
            merge_allowed_fields(plan, PlanPatch(exit_ticket=items))
    assert merge_allowed_fields(plan, PlanPatch(exit_ticket=[item])) is plan
