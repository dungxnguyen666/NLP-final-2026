"""Exercise the three lesson agents with the B16 fixtures and structured LLM mock."""

import json

import pytest

from backend.agents.critic import review_lesson_plan
from backend.agents.curriculum import build_curriculum_spec
from backend.agents.designer import draft_lesson_plan, patch_lesson_plan
from backend.llm_client import LLMError
from backend.patching import merge_allowed_fields
from backend.schemas import (
    ActivityPatch,
    BloomAssessmentItem,
    CurriculumSpec,
    Issue,
    LessonPlan,
    LessonSyllabus,
    PlanPatch,
    RetrievedContext,
    ReviewResult,
    TextbookChunk,
)
from backend.validators import run_validators
from tests.fixtures.mock_llm_client import FIXTURES_DIR, MockLLMClient


@pytest.fixture
def lesson_inputs():
    plan = LessonPlan.model_validate_json((FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8"))
    rows = json.loads((FIXTURES_DIR / "mock_syllabus_index.json").read_text(encoding="utf-8"))
    syllabus = next(LessonSyllabus.model_validate(row) for row in rows if row["lesson_id"] == "B16")
    chunks = [
        TextbookChunk.model_validate_json(line)
        for line in (FIXTURES_DIR / "mock_chunks.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    context = RetrievedContext(
        lesson_id="B16",
        current_lesson_chunks=[chunk for chunk in chunks if chunk.lesson_id == "B16"],
        background_chunks=[chunk for chunk in chunks if chunk.lesson_id != "B16"],
        allowed_lesson_ids=["B15", "B16"],
    )
    return plan, syllabus, context


def test_b16_agents_preserve_scope_and_propose_local_repair(lesson_inputs):
    fixture_plan, syllabus, context = lesson_inputs
    llm = MockLLMClient()
    spec = build_curriculum_spec(context, fixture_plan.profile, syllabus.objectives, llm=llm)
    plan = draft_lesson_plan(spec, context, fixture_plan.profile, llm=llm)
    review = review_lesson_plan(plan, spec, context, [], llm=llm)
    patch = patch_lesson_plan(plan, review, [], llm=llm)

    assert [call.schema_name for call in llm.calls] == [
        "CurriculumSpec", "LessonPlan", "IndependentSolutions", "AnswerComparison", "ReviewResult", "PlanPatchReply",
    ]
    assert all("B17" not in call.user_prompt for call in llm.calls[:4])
    assert spec.confirmed_objectives == syllabus.objectives
    assert plan.review_status == "DRAFT"
    assert plan.version == 0
    assert plan.profile == fixture_plan.profile
    assert review.blocking_count == 1
    assert set(review.perspective_notes) == {"support", "standard", "extension", "teacher"}
    update, = patch.patches
    assert update.activity_id == "practice"
    practice = next(activity for activity in plan.activities if activity.id == "practice")
    assert update.tiers[1:] == practice.tiers[1:]
    assert update.tiers[0].hints == [*practice.tiers[0].hints, "Đổi dấu: -(-4) = 4."]


def test_curriculum_cannot_replace_confirmed_inputs(lesson_inputs):
    plan, syllabus, context = lesson_inputs
    llm = MockLLMClient([CurriculumSpec(
        lesson_id="B17", title="Bản đề xuất", duration_min=90, buffer_min=1,
        allowed_chunk_ids=["T2_B17_DEF01"], time_allocation={"practice": 20},
    )])

    spec = build_curriculum_spec(context, plan.profile, syllabus.objectives[:1], llm=llm)

    assert spec.lesson_id == context.lesson_id
    assert spec.confirmed_objectives == syllabus.objectives[:1]
    assert spec.duration_min == 45
    assert spec.buffer_min == 5
    assert "T2_B17_DEF01" not in spec.allowed_chunk_ids


def test_curriculum_fits_an_over_budget_allocation_to_the_locked_duration(lesson_inputs):
    plan, syllabus, context = lesson_inputs
    llm = MockLLMClient([CurriculumSpec(
        lesson_id="B16", title="Hàm số bậc hai", duration_min=45, buffer_min=5,
        time_allocation={"warmup": 5, "theory": 15, "practice": 30},
    )])

    spec = build_curriculum_spec(context, plan.profile, syllabus.objectives, llm=llm)

    assert spec.time_allocation == {"warmup": 4, "theory": 12, "practice": 24}
    assert sum(spec.time_allocation.values()) + spec.buffer_min == plan.profile.duration_min


def test_draft_keeps_bad_citations_for_validators_and_never_invents_a_source(lesson_inputs):
    plan, syllabus, context = lesson_inputs
    spec = build_curriculum_spec(context, plan.profile, syllabus.objectives, llm=MockLLMClient())
    question = BloomAssessmentItem(
        id="ET1", bloom_level="remember", question="Hệ số a của y = 2x^2 là?",
        options=["A. 2", "B. 0", "C. 1", "D. -2"], answer="A. Hệ số của x^2 là 2.",
        source_chunk_ids=["T2_B17_DEF01"],
    )
    bad_plan = plan.model_copy(update={"source_chunk_ids": ["T2_B17_DEF01"], "exit_ticket": [question]})

    draft = draft_lesson_plan(spec, context, plan.profile, llm=MockLLMClient([bad_plan]))

    assert draft.source_chunk_ids == ["T2_B17_DEF01"]
    assert any(issue.severity == "critical" for issue in run_validators(draft, spec, context))
    assert draft.exit_ticket[0].source_chunk_ids == []
    assert any("ET1" in warning for warning in draft.warnings)


def test_draft_retries_once_with_a_shorter_context_when_request_is_too_large(lesson_inputs):
    plan, syllabus, context = lesson_inputs
    long_chunks = [
        chunk.model_copy(update={"content_md": chunk.content_md + " nội dung" * 200})
        for chunk in context.current_lesson_chunks
    ]
    context = context.model_copy(update={"current_lesson_chunks": long_chunks})
    spec = build_curriculum_spec(context, plan.profile, syllabus.objectives, llm=MockLLMClient())
    llm = MockLLMClient([LLMError("api_error", status_code=413), plan])

    draft_lesson_plan(spec, context, plan.profile, llm=llm)

    first, second = [call.user_prompt for call in llm.calls]
    assert len(second) < len(first)
    ids = [{c["chunk_id"] for c in json.loads(p)["context"]["current_lesson_chunks"]} for p in (first, second)]
    assert ids[0] == ids[1]


def test_critic_keeps_hard_errors_blocking(lesson_inputs):
    plan, syllabus, context = lesson_inputs
    spec = build_curriculum_spec(context, plan.profile, syllabus.objectives, llm=MockLLMClient())
    issue = Issue(severity="critical", code="TIME", evidence="Vượt thời lượng", suggestion="Giảm thời lượng")
    review = ReviewResult(
        passed=True,
        perspective_notes=dict.fromkeys(("support", "standard", "extension", "teacher"), "Đã đánh giá"),
    )

    result = review_lesson_plan(plan, spec, context, [issue], llm=MockLLMClient([review]))

    assert not result.passed
    assert result.blocking_count == 1


def test_patch_rejects_changes_to_unflagged_nested_fields(lesson_inputs):
    plan, _, _ = lesson_inputs
    review = ReviewResult.model_validate_json((FIXTURES_DIR / "mock_review_result.json").read_text(encoding="utf-8"))
    practice = next(activity for activity in plan.activities if activity.id == "practice")
    support, *other_tiers = practice.tiers
    changed_support = support.model_copy(update={"hints": ["Gợi ý mới"], "answer": "Đáp án khác"})
    bad_patch = PlanPatch(patches=[ActivityPatch(activity_id="practice", tiers=[changed_support, *other_tiers])])

    with pytest.raises(ValueError, match="unflagged field"):
        patch_lesson_plan(plan, review, [], llm=MockLLMClient([bad_patch, bad_patch]))


def test_draft_prompt_requires_live_pivot_and_compact_context_preserves_scope(lesson_inputs):
    from backend.agents._shared import compact_context_payload
    from backend.agents.designer import DRAFT_PROMPT

    _, _, context = lesson_inputs
    assert "pivot_rules" in DRAFT_PROMPT
    assert "Live Pivot" in DRAFT_PROMPT

    compact = compact_context_payload(context)
    serialized = json.dumps(compact, ensure_ascii=False)
    assert "B17" not in serialized
    assert "schema_version" not in serialized
    assert "pdf_page_index" not in serialized
    assert "source_file" not in serialized
    assert compact["current_lesson_chunks"][0]["printed_page"] == context.current_lesson_chunks[0].printed_page
    assert compact["current_lesson_chunks"][0]["content_md"] == context.current_lesson_chunks[0].content_md


def test_patch_normalizes_activity_prefix_and_ignores_minor_when_critical_present(lesson_inputs):
    plan, _, _ = lesson_inputs
    practice = next(activity for activity in plan.activities if activity.id == "practice")
    review = ReviewResult(
        passed=False,
        blocking_count=1,
        perspective_notes=dict.fromkeys(("support", "standard", "extension", "teacher"), "OK"),
        issues=[
            Issue(
                severity="critical",
                source="critic",
                code="HINT_GAP",
                activity_id="practice",
                field_path="practice.tiers[0].hints",
                evidence="Thiếu gợi ý đổi dấu.",
                suggestion="Thêm gợi ý.",
            ),
            Issue(
                severity="minor",
                source="math_verifier",
                code="MATH_VERIFICATION_UNSUPPORTED",
                activity_id="practice",
                field_path="activities[2].tiers[1].verification",
                evidence="Chưa có spec.",
                suggestion="Bổ sung nếu cần.",
            ),
        ],
    )
    support, *rest = practice.tiers
    valid_patch = PlanPatch(patches=[
        ActivityPatch(
            activity_id="practice",
            tiers=[support.model_copy(update={"hints": [*support.hints, "Chú ý đổi dấu."]}), *rest],
        )
    ])
    result = patch_lesson_plan(plan, review, [], llm=MockLLMClient([valid_patch]))
    assert result.patches[0].activity_id == "practice"

    unrelated_tier1 = PlanPatch(patches=[
        ActivityPatch(
            activity_id="practice",
            tiers=[support, rest[0].model_copy(update={"task": "Đổi đề ngoài vùng sửa"}), *rest[1:]],
        )
    ])
    with pytest.raises(ValueError, match="unflagged field"):
        patch_lesson_plan(plan, review, [], llm=MockLLMClient([unrelated_tier1, unrelated_tier1]))


def test_patch_couples_math_verification_and_answer_and_handles_time_budget(lesson_inputs):
    plan, _, _ = lesson_inputs
    practice = next(activity for activity in plan.activities if activity.id == "practice")
    support, standard, extension = practice.tiers
    math_issue = Issue(
        severity="critical",
        source="math_verifier",
        code="MATH_VERIFICATION_FAILED",
        activity_id="practice",
        field_path="activities[2].tiers[0].verification",
        evidence="Sai tọa độ đỉnh.",
        suggestion="Sửa đáp án và verification.",
    )
    empty_review = ReviewResult(
        passed=False,
        blocking_count=1,
        perspective_notes=dict.fromkeys(("support", "standard", "extension", "teacher"), "OK"),
    )
    coupled_patch = PlanPatch(patches=[
        ActivityPatch(
            activity_id="practice",
            tiers=[
                support.model_copy(update={
                    "answer": "Đỉnh I(2; -1).",
                    "verification": support.verification.model_copy(update={"expected_x": 2}),
                }),
                standard,
                extension,
            ],
        )
    ])
    patched = patch_lesson_plan(plan, empty_review, [math_issue], llm=MockLLMClient([coupled_patch]))
    assert patched.patches[0].tiers[0].answer == "Đỉnh I(2; -1)."

    cross_tier_patch = PlanPatch(patches=[
        ActivityPatch(
            activity_id="practice",
            tiers=[support, standard.model_copy(update={"answer": "Sửa nhầm tầng 1"}), extension],
        )
    ])
    with pytest.raises(ValueError, match="unflagged field"):
        patch_lesson_plan(plan, empty_review, [math_issue], llm=MockLLMClient([cross_tier_patch, cross_tier_patch]))

    time_issue = Issue(
        severity="critical",
        source="validator",
        code="TIME_BUDGET_EXCEEDED",
        activity_id=None,
        field_path="activities",
        evidence="Vượt tổng phút.",
        suggestion="Giảm phút một số hoạt động.",
    )
    time_patch = PlanPatch(patches=[ActivityPatch(activity_id="warmup", minutes=4)])
    assert patch_lesson_plan(plan, empty_review, [time_issue], llm=MockLLMClient([time_patch])).patches[0].minutes == 4


def test_critic_normalizes_vietnamese_perspective_aliases(lesson_inputs):
    plan, syllabus, context = lesson_inputs
    spec = build_curriculum_spec(context, plan.profile, syllabus.objectives, llm=MockLLMClient())
    review = ReviewResult.model_construct(
        passed=True,
        blocking_count=0,
        quality_score=90.0,
        perspective_notes={
            "Hỗ trợ": "Gợi ý rõ ràng.",
            "Tiêu chuẩn": "Chỉ dẫn đầy đủ.",
            "Mở rộng": "Đào sâu hợp lý.",
            "Giáo viên": "Điều phối khả thi.",
        },
        issues=[],
    )
    result = review_lesson_plan(plan, spec, context, [], llm=MockLLMClient([review]))
    assert set(result.perspective_notes) == {"support", "standard", "extension", "teacher"}
    assert result.perspective_notes["support"] == "Gợi ý rõ ràng."

    incomplete = ReviewResult(passed=True, perspective_notes={"support": "OK"})
    with pytest.raises(ValueError, match="four perspectives"):
        review_lesson_plan(plan, spec, context, [], llm=MockLLMClient([incomplete]))


def test_patch_ignores_explicit_none_optional_fields(lesson_inputs):
    plan, _, _ = lesson_inputs
    review = ReviewResult(
        passed=False,
        blocking_count=1,
        perspective_notes=dict.fromkeys(("support", "standard", "extension", "teacher"), "OK"),
        issues=[
            Issue(
                severity="major",
                source="critic",
                code="DESC_CLARITY",
                activity_id="practice",
                field_path="description",
                evidence="Mô tả chưa rõ.",
                suggestion="Viết rõ hơn.",
            )
        ],
    )
    patch_with_nulls = PlanPatch(patches=[
        ActivityPatch.model_validate({"activity_id": "practice", "description": "Mô tả mới rõ hơn.", "minutes": None})
    ])
    patched = patch_lesson_plan(plan, review, [], llm=MockLLMClient([patch_with_nulls]))
    assert patched.patches[0].description == "Mô tả mới rõ hơn."


def test_draft_prompt_enforces_5512_self_contained_tasks_and_compact_patch_payload_trims_untouched_activities(
    lesson_inputs,
):
    from backend.agents.curriculum import CURRICULUM_PROMPT
    from backend.agents.designer import DRAFT_PROMPT

    assert "warmup" in CURRICULUM_PROMPT and "application" in CURRICULUM_PROMPT
    assert "4 hoạt động" in DRAFT_PROMPT
    assert "tự đủ dữ kiện" in DRAFT_PROMPT
    assert "$...$" in DRAFT_PROMPT
    assert "trường answer" in DRAFT_PROMPT

    plan, _, _ = lesson_inputs
    practice = next(activity for activity in plan.activities if activity.id == "practice")
    support, standard, extension = practice.tiers

    critical_math = Issue(
        severity="critical",
        source="math_verifier",
        code="MATH_VERIFICATION_FAILED",
        activity_id="practice",
        field_path="activities[2].tiers[0].verification",
        evidence="Sai tọa độ đỉnh.",
        suggestion="Sửa đáp án và verification.",
    )
    minor_noise = [
        Issue(
            severity="minor",
            source="math_verifier",
            code="MATH_VERIFICATION_UNSUPPORTED",
            activity_id=act.id,
            field_path=f"activities[{idx}].tiers[0].verification",
            evidence="Chưa hỗ trợ tự động.",
            suggestion="Rà soát thủ công.",
        )
        for idx, act in enumerate(plan.activities)
        if act.id != "practice"
    ]
    review = ReviewResult(
        passed=False,
        blocking_count=1,
        perspective_notes=dict.fromkeys(("support", "standard", "extension", "teacher"), "OK"),
        issues=[critical_math, *minor_noise],
    )
    patch = PlanPatch(patches=[
        ActivityPatch(
            activity_id="practice",
            tiers=[
                support.model_copy(update={
                    "answer": "Hoành độ đỉnh x = 2, tung độ y = -1.",
                    "verification": support.verification.model_copy(update={"expected_x": 2}),
                }),
                standard,
                extension,
            ],
        )
    ])
    llm = MockLLMClient([patch])
    patch_lesson_plan(plan, review, [critical_math], llm=llm)

    sent_payload = json.loads(llm.calls[-1].user_prompt)
    assert "target_activities" in sent_payload
    assert "other_activities_minutes" in sent_payload
    assert "plan" not in sent_payload
    assert [a["id"] for a in sent_payload["target_activities"]] == ["practice"]
    other_ids = {item["id"] for item in sent_payload["other_activities_minutes"]}
    assert "practice" not in other_ids
    assert other_ids == {a.id for a in plan.activities if a.id != "practice"}
    assert len(sent_payload["issues"]) == 1
    assert sent_payload["issues"][0]["code"] == "MATH_VERIFICATION_FAILED"


def test_patch_keeps_the_requested_fix_and_drops_unrelated_extras(lesson_inputs):
    """Seen with a live model: a correct fix came together with new pivot rules, and everything was rejected."""
    plan, _, _ = lesson_inputs
    practice = next(activity for activity in plan.activities if activity.id == "practice")
    support, standard, extension = practice.tiers
    review = ReviewResult(
        passed=False, blocking_count=1,
        perspective_notes=dict.fromkeys(("support", "standard", "extension", "teacher"), "OK"),
        issues=[Issue(
            severity="critical", source="critic", code="WRONG_ANSWER", activity_id="practice",
            field_path="tiers[0].answer", evidence="Đáp án sai.", suggestion="Sửa đáp án.",
        )],
    )
    reply = PlanPatch(
        patches=[
            ActivityPatch(activity_id="practice", description="Mô tả tự ý đổi", tiers=[
                support.model_copy(update={"answer": "Đáp án đã sửa."}),
                standard.model_copy(update={"task": "Đề tự ý đổi"}),
                extension,
            ]),
            ActivityPatch(activity_id="warmup", minutes=1),
        ],
        pivot_rules=["Quy tắc tự ý thêm"],
    )
    result = patch_lesson_plan(plan, review, [], llm=MockLLMClient([reply]))
    merged = merge_allowed_fields(plan, result)
    expected = plan.model_copy(deep=True)
    next(a for a in expected.activities if a.id == "practice").tiers[0].answer = "Đáp án đã sửa."
    assert merged.activities == expected.activities
    assert merged.pivot_rules == plan.pivot_rules


def _math_issue(plan, tier_index):
    index, practice = next((i, a) for i, a in enumerate(plan.activities) if a.id == "practice")
    return practice, Issue(
        severity="critical", source="math_verifier", code="MATH_VERIFICATION_FAILED", activity_id="practice",
        field_path=f"activities[{index}].tiers[{tier_index}].verification",
        evidence="Kết quả không khớp.", suggestion="Tự giải lại đề trước khi sửa.",
    )


def _blocked_review():
    return ReviewResult(
        passed=False, blocking_count=1,
        perspective_notes=dict.fromkeys(("support", "standard", "extension", "teacher"), "OK"),
    )


def test_patch_accepts_a_reply_that_lists_only_the_changed_fields(lesson_inputs):
    """Seen with a live model: a correct fix named one tier and one field, and was rejected as incomplete."""
    plan, _, _ = lesson_inputs
    practice, issue = _math_issue(plan, 1)
    fix = {"problem_type": "numeric_expression", "expression": "C(9,4) - C(5,4)", "expected_value": 121}
    reply = {
        "patches": [{"activity_id": "practice", "tiers": [{"tier": "standard", "verification": fix}]}],
        "pivot_rules": [], "requires_replan": False,
    }
    llm = MockLLMClient([reply])

    merged = merge_allowed_fields(plan, patch_lesson_plan(plan, _blocked_review(), [issue], llm=llm))

    expected = plan.model_copy(deep=True)
    tiers = next(a for a in expected.activities if a.id == "practice").tiers
    tiers[1] = tiers[1].model_validate({**tiers[1].model_dump(), "verification": fix})
    assert merged.activities == expected.activities
    assert merged.pivot_rules == plan.pivot_rules
    assert len(llm.calls) == 1


def test_patch_never_keeps_an_old_check_for_a_rewritten_answer(lesson_inputs):
    plan, _, _ = lesson_inputs
    practice, issue = _math_issue(plan, 0)
    assert practice.tiers[0].verification is not None
    tiers = {
        "same answer": {"tier": "support", "answer": practice.tiers[0].answer, "expected_product": "Bảng kết quả."},
        "new answer": {"tier": "support", "answer": "Đáp án mới."},
        "explicit null": {"tier": "support", "verification": None},
    }
    kept = {}
    for name, tier in tiers.items():
        llm = MockLLMClient([{"patches": [{"activity_id": "practice", "tiers": [tier]}]}])
        patch = patch_lesson_plan(plan, _blocked_review(), [issue], llm=llm)
        kept[name] = patch.patches[0].tiers[0].verification is not None
    assert kept == {"same answer": True, "new answer": False, "explicit null": False}


def test_refused_or_empty_patch_is_asked_for_once_more(lesson_inputs):
    plan, _, _ = lesson_inputs
    practice, issue = _math_issue(plan, 0)
    support = practice.tiers[0]
    good = {"patches": [{"activity_id": "practice", "tiers": [{"tier": "support", "answer": "Đáp án mới."}]}]}
    refused = {"patches": [{"activity_id": "practice", "tiers": [{"tier": "support", "task": "Đề khác."}]}]}
    unchanged = {"patches": [{"activity_id": "practice", "tiers": [{"tier": "support", "answer": support.answer}]}]}
    duplicated = {"patches": [{"activity_id": "practice", "tiers": [
        {"tier": "support", "answer": "Một."}, {"tier": "support", "answer": "Hai."},
    ]}]}
    for first in (refused, unchanged, duplicated):
        llm = MockLLMClient([first, good])
        patch = patch_lesson_plan(plan, _blocked_review(), [issue], llm=llm)
        assert patch.patches[0].tiers[0].answer == "Đáp án mới."
        assert len(llm.calls) == 2
        assert "fix_previous_errors" not in json.loads(llm.calls[0].user_prompt)
        assert json.loads(llm.calls[1].user_prompt)["fix_previous_errors"]

    twice = MockLLMClient([unchanged, unchanged])
    assert patch_lesson_plan(plan, _blocked_review(), [issue], llm=twice).patches == []
    assert len(twice.calls) == 2


def test_patch_can_add_a_missing_tier_without_repeating_the_others(lesson_inputs):
    plan, _, _ = lesson_inputs
    practice = next(a for a in plan.activities if a.id == "practice")
    support, standard, extension = practice.tiers
    short_plan = plan.model_copy(update={"activities": [
        a.model_copy(update={"tiers": [support, extension]}) if a.id == "practice" else a for a in plan.activities
    ]})
    issue = Issue(
        severity="critical", source="validator", code="MISSING_REQUIRED_TIER", activity_id="practice",
        field_path=f"activities[{plan.activities.index(practice)}].tiers", evidence="Thiếu tầng.", suggestion="Bổ sung.",
    )
    reply = {"patches": [{"activity_id": "practice", "tiers": [standard.model_dump(mode="json", exclude_none=True)]}]}
    patch = patch_lesson_plan(short_plan, _blocked_review(), [issue], llm=MockLLMClient([reply]))
    assert patch.patches[0].tiers == [support, standard, extension]
