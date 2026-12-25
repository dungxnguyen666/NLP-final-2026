import json

import pytest

from backend import graph, ingest, retrieval, validators
from backend.agents._shared import PROMPT_VERSION_TAG
from backend.agents.curriculum import build_curriculum_spec
from backend.llm_client import LLMError
from backend.schemas import (
    Activity,
    ActivityPatch,
    BloomAssessmentItem,
    CombinatoricsSpec,
    GraphState,
    Issue,
    LessonPlan,
    LessonSyllabus,
    MathVerificationResult,
    PlanPatch,
    QuadraticVertexSpec,
    RetrievedContext,
    ReviewResult,
    RoutingRequest,
    TextbookChunk,
    TierTask,
    VersionSnapshot,
)
from tests.fixtures.mock_llm_client import FIXTURES_DIR, MockLLMClient, confirmed_answers, matching_solutions


@pytest.fixture
def workflow_inputs(monkeypatch):
    plan = LessonPlan.model_validate_json((FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8"))
    entries = json.loads((FIXTURES_DIR / "mock_syllabus_index.json").read_text(encoding="utf-8"))
    syllabus = {entry["lesson_id"]: LessonSyllabus.model_validate(entry) for entry in entries}
    monkeypatch.setattr(ingest, "load_syllabus", lambda _: syllabus)
    chunks = [
        TextbookChunk.model_validate_json(line)
        for line in (FIXTURES_DIR / "mock_chunks.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    context = RetrievedContext(
        lesson_id="B16",
        current_lesson_chunks=[chunk for chunk in chunks if chunk.lesson_id == "B16"],
        background_chunks=[chunk for chunk in chunks if chunk.lesson_id == "B15"],
        allowed_lesson_ids=["B15", "B16"],
    )
    state = GraphState(request=RoutingRequest(mode="create", lesson_id="B16"), profile=plan.profile, context=context)
    spec = build_curriculum_spec(context, plan.profile, syllabus["B16"].objectives, llm=MockLLMClient())
    return state, spec, plan


FIXTURE_PLAN = LessonPlan.model_validate_json((FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8"))


def audited(score=90):
    return ReviewResult(
        answer_checks=confirmed_answers(FIXTURE_PLAN),
        passed=True, quality_score=score,
        perspective_notes=dict.fromkeys(("support", "standard", "extension", "teacher"), "Đã kiểm tra."),
    )


def time_issue(*, local=True):
    return Issue(
        severity="critical", code="TIME", evidence="Vượt thời lượng.", suggestion="Giảm số phút.",
        activity_id="practice" if local else None,
        field_path="activities[2].minutes" if local else "activities",
    )


# VERIFIED needs at least one task that SymPy really recomputed.
MATH_PASS = MathVerificationResult(status="PASS", problem_type="quadratic_vertex", reason="Khớp SymPy.")


def install_mocks(monkeypatch, responses, validate, math_results=(MATH_PASS,)):
    llm = MockLLMClient(responses)
    monkeypatch.setattr(graph, "get_llm_client", lambda: llm)
    if validate is not None:
        monkeypatch.setattr(
            validators, "run_validators_with_math", lambda *args: (validate(*args), list(math_results))
        )
    return llm


def test_reviews_v2_and_stops_at_first_unblocked_plan(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    validated = []

    def validate(candidate, spec, context):
        validated.append(candidate.version)
        return [time_issue()] if candidate.version < 2 else []

    llm = install_mocks(monkeypatch, [
        spec, plan, audited(), PlanPatch(patches=[ActivityPatch(activity_id="practice", minutes=14)]),
        audited(), PlanPatch(patches=[ActivityPatch(activity_id="practice", minutes=13)]), audited(),
    ], validate)
    result = graph.run_graph(state)

    assert validated == [0, 1, 2]
    assert [call.schema_name for call in llm.calls] == [
        "CurriculumSpec", "LessonPlan", "TeachingDetails", "IndependentSolutions", "AnswerComparison", "ReviewResult",
        "PlanPatchReply", "IndependentSolutions", "AnswerComparison", "ReviewResult", "PlanPatchReply", "IndependentSolutions", "AnswerComparison", "ReviewResult", "TeachingDetails",
    ]
    assert result.status == result.plan.review_status == "VERIFIED"
    assert result.attempt == result.plan.version == 2
    assert [item.version for item in result.history] == [0, 1, 2]
    assert result.history[2].plan.parent_id == result.history[1].plan.id
    assert result.history[2].patched_activity_ids == ["practice"]
    assert result.history[2].diff_summary
    assert result.token_usage.total_tokens > 0
    assert state.plan is None and not state.history
    result.plan.activities[2].minutes = 20
    assert result.history[2].plan.activities[2].minutes == 13


def test_clean_draft_exits_without_repair(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    llm = install_mocks(monkeypatch, [spec, plan, audited()], lambda *_: [])
    result = graph.run_graph(state)
    assert result.status == "VERIFIED"
    assert result.attempt == 0
    assert [call.schema_name for call in llm.calls] == ["CurriculumSpec", "LessonPlan", "TeachingDetails", "IndependentSolutions", "AnswerComparison", "ReviewResult"]


def test_wrong_exit_ticket_answer_is_repaired_in_place(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    question = BloomAssessmentItem(
        id="ET1", question="Hệ số của $x^2$ trong $(x+3)^5$ là?", options=["A. 90", "B. 270"], answer="A. 90",
    )
    plan = plan.model_copy(update={"exit_ticket": [question]})
    fixed = plan.model_copy(update={"exit_ticket": [question.model_copy(update={"answer": "B. 270"})]})
    solved = matching_solutions(fixed)
    agreeing = audited().model_copy(update={"answer_checks": confirmed_answers(plan)})
    llm = install_mocks(monkeypatch, [
        spec, plan, solved, agreeing, {"exit_ticket": [{"id": "ET1", "answer": "B. 270"}]}, solved, agreeing,
    ], lambda *_: [])

    result = graph.run_graph(state)

    assert result.status == "VERIFIED", result.plan.warnings
    assert [call.schema_name for call in llm.calls].count("LessonPlan") == 1
    assert [issue.code for issue in result.history[0].review.issues] == ["ANSWER_INCORRECT"]
    assert result.plan.exit_ticket[0].answer == "B. 270"
    assert result.plan.activities == plan.activities
    assert result.history[1].diff_summary == ["Giáo án: cập nhật exit_ticket"]


@pytest.mark.parametrize("status", ["reviewed", "draft"])
def test_unconfirmed_objectives_are_used_provisionally(monkeypatch, workflow_inputs, status):
    state, spec, plan = workflow_inputs
    syllabus = ingest.load_syllabus(ingest.DEFAULT_SYLLABUS_PATH)
    lesson = syllabus["B16"]
    objectives = [objective.model_copy(update={"status": status}) for objective in lesson.objectives]
    syllabus["B16"] = lesson.model_copy(update={"objectives": objectives})
    install_mocks(monkeypatch, [spec, plan, audited()], lambda *_: [])

    result = graph.run_graph(state)

    assert result.spec.confirmed_objectives == objectives
    assert result.plan.objectives == [objective.text for objective in objectives]
    assert result.status == result.plan.review_status == "NEEDS_REVIEW"
    assert any("mục tiêu tạm" in warning for warning in result.plan.warnings)


def test_empty_syllabus_asks_for_objectives_instead_of_drafting(monkeypatch, workflow_inputs):
    state, _, _ = workflow_inputs
    syllabus = ingest.load_syllabus(ingest.DEFAULT_SYLLABUS_PATH)
    syllabus["B16"] = syllabus["B16"].model_copy(update={"objectives": []})
    llm = install_mocks(monkeypatch, [], lambda *_: [])

    result = graph.run_graph(state)

    assert result.status == "FAILED" and result.plan is None
    assert result.hard_issues[0].code == "OBJECTIVES_REQUIRED"
    assert not llm.calls


def test_real_math_results_are_saved_and_trigger_patch(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    spec = spec.model_copy(update={
        "confirmed_objectives": [
            objective.model_copy(update={"status": "confirmed"}) for objective in spec.confirmed_objectives
        ],
    })
    state = state.model_copy(update={"spec": spec})
    practice = plan.activities[2]
    support, *other_tiers = practice.tiers
    invalid = support.model_copy(update={"verification": support.verification.model_copy(update={"expected_x": -2})})
    wrong_practice = practice.model_copy(update={"tiers": [invalid, *other_tiers]})
    wrong_plan = plan.model_copy(update={"activities": [*plan.activities[:2], wrong_practice, *plan.activities[3:]]})
    patch = PlanPatch(patches=[ActivityPatch(activity_id="practice", tiers=practice.tiers)])
    llm = install_mocks(monkeypatch, [wrong_plan, audited(), patch, audited()], None)

    result = graph.run_graph(state)

    assert result.status == "VERIFIED", result.hard_issues
    assert [call.schema_name for call in llm.calls] == [
        "LessonPlan", "TeachingDetails", "IndependentSolutions", "AnswerComparison", "ReviewResult", "PlanPatchReply", "IndependentSolutions", "AnswerComparison", "ReviewResult",
    ]
    first, final = result.history
    assert first.math_results[0].status == "FAIL"
    assert any(issue.code == "MATH_VERIFICATION_FAILED" for issue in first.hard_issues)
    assert len(final.math_results) == 3
    assert all(item.status == "PASS" for item in final.math_results)
    assert result.math_results == final.math_results


@pytest.mark.parametrize(("lesson_id", "task", "answer", "verification", "expected_status"), [
    ("B01", "Cho biết câu 2 < 3 có phải mệnh đề không.", "Có, đây là một mệnh đề đúng.", None, "UNSUPPORTED"),
    (
        "B16", "Tìm đỉnh của parabol y = -2x^2 - 2x + 4.", "Đỉnh I(-1/2; 9/2).",
        QuadraticVertexSpec(a=-2, b=-2, c=4, expected_x="-1/2", expected_y="9/2"), "PASS",
    ),
    (
        "B24", "Tính số cách chọn 2 phần tử từ 5 phần tử.", "Có 10 cách.",
        CombinatoricsSpec(operation="C", n=5, k=2, expected_value=10), "PASS",
    ),
])
def test_real_retrieval_validator_and_sympy_across_both_volumes(
    monkeypatch, lesson_id, task, answer, verification, expected_status,
):
    syllabus = ingest.load_syllabus(ingest.DEFAULT_SYLLABUS_PATH)[lesson_id]
    texts = [objective.text for objective in syllabus.objectives]
    profile = graph.ClassroomProfile(
        duration_min=45, class_size=40, support_pct=30, standard_pct=50, extension_pct=20,
    )
    context = retrieval.retrieve_context(lesson_id, profile)
    source = context.current_lesson_chunks[0].chunk_id
    spec = graph.CurriculumSpec(
        lesson_id=lesson_id, title=syllabus.title, duration_min=45, buffer_min=5,
        time_allocation={"practice": 40},
    )
    tiers = [
        TierTask(tier=tier, task=task, answer=answer, source_chunk_ids=[source], verification=verification)
        for tier in ("support", "standard", "extension")
    ]
    draft = LessonPlan(
        id="draft", lesson_id=lesson_id, title=syllabus.title, source="SGK Toán 10", profile=profile,
        objectives=texts, worksheet=[task], answer=answer, source_chunk_ids=[source],
        activities=[Activity(
            id="practice", phase="Luyện tập", title="Nhiệm vụ chung", minutes=40, shared_core=task,
            objective_ids=[objective.id for objective in syllabus.objectives], source_chunk_ids=[source], tiers=tiers,
        )],
    )
    install_mocks(monkeypatch, [spec, draft, audited()], None)
    state = GraphState(
        request=RoutingRequest(mode="create", lesson_id=lesson_id, objectives=texts), profile=profile,
    )

    result = graph.run_graph(state)

    assert result.status == ("VERIFIED" if expected_status == "PASS" else "NEEDS_REVIEW"), result.hard_issues
    assert result.plan.lesson_id == lesson_id
    assert source in result.retrieved_context_ids
    assert [item.status for item in result.math_results] == [expected_status] * 3


def test_classroom_change_retrieves_again_and_creates_new_version(monkeypatch, workflow_inputs):
    state, spec, previous = workflow_inputs
    new_profile = previous.profile.model_copy(update={"class_size": 35})
    request = RoutingRequest(mode="edit", lesson_id="B16", profile=new_profile)
    state = state.model_copy(update={"plan": previous, "request": request, "spec": spec})
    retrieved = []

    def retrieve(lesson_id, profile):
        retrieved.append((lesson_id, profile))
        return state.context

    monkeypatch.setattr(retrieval, "retrieve_context", retrieve)
    llm = install_mocks(monkeypatch, [spec, previous, audited()], lambda *_: [])
    result = graph.run_graph(state)

    assert retrieved == [("B16", new_profile)]
    assert llm.calls[0].schema_name == "CurriculumSpec"
    assert result.status == "VERIFIED"
    assert result.plan.profile == new_profile
    assert result.plan.parent_id == previous.id and result.plan.version == previous.version + 1
    assert "Giáo án: cập nhật profile" in result.history[0].diff_summary


def test_invalid_patch_falls_back_to_reviewed_draft(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    install_mocks(monkeypatch, [
        spec, plan, audited(), PlanPatch(patches=[ActivityPatch(activity_id="review", minutes=5)]),
    ], lambda *_: [time_issue()])
    result = graph.run_graph(state)
    assert result.status == result.plan.review_status == "NEEDS_REVIEW"
    assert result.attempt == 1
    assert result.plan.id == result.history[0].plan.id
    assert len(result.history) == 1
    assert any("WORKFLOW_PATCH" in warning for warning in result.plan.warnings)


def test_global_blocker_redrafts_and_reviews_with_same_scope(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    rewritten = plan.model_copy(update={"worksheet": ["Phiếu đã chia lại thời gian."]})
    llm = install_mocks(monkeypatch, [spec, plan, audited(), rewritten, audited()], lambda candidate, *_: (
        [time_issue(local=False)] if candidate.version == 0 else []
    ))
    result = graph.run_graph(state)
    assert result.status == "VERIFIED"
    assert result.attempt == result.plan.version == 1
    assert result.plan.worksheet == rewritten.worksheet
    assert result.plan.parent_id == result.history[0].plan.id
    assert json.loads(llm.calls[6].user_prompt)["repair_issues"][0]["code"] == "TIME"


def test_exhausted_repairs_select_best_reviewed_version(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    install_mocks(monkeypatch, [
        spec, plan, audited(95), PlanPatch(patches=[ActivityPatch(activity_id="practice", minutes=14)]),
        audited(80), PlanPatch(patches=[ActivityPatch(activity_id="practice", minutes=13)]), audited(70),
    ], lambda *_: [time_issue()])
    result = graph.run_graph(state)
    assert result.status == "NEEDS_REVIEW"
    assert result.attempt == 2 and len(result.history) == 3
    assert result.plan.version == 0
    assert any("TIME" in warning for warning in result.plan.warnings)


def test_missing_validator_does_not_mark_draft_verified(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs

    def unavailable(*_):
        raise NotImplementedError

    llm = install_mocks(monkeypatch, [spec, plan, audited()], unavailable)
    result = graph.run_graph(state)
    assert result.status == "NEEDS_REVIEW"
    assert result.hard_issues[0].code == "VALIDATOR_UNAVAILABLE"
    assert result.attempt == 0 and llm.calls[-1].schema_name == "ReviewResult"


def test_failed_review_never_selects_unreviewed_candidate(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    install_mocks(monkeypatch, [
        spec, plan, audited(), PlanPatch(patches=[ActivityPatch(activity_id="practice", minutes=14)]),
        LLMError("timeout"),
    ], lambda *_: [time_issue()])
    result = graph.run_graph(state)
    assert result.status == "NEEDS_REVIEW"
    assert result.plan.version == 0 and [snapshot.version for snapshot in result.history] == [0]
    assert any("WORKFLOW_REVIEW" in warning for warning in result.plan.warnings)


def test_rank_prioritizes_blockers_then_major_count_then_quality(workflow_inputs):
    _, _, plan = workflow_inputs
    major = time_issue().model_copy(update={"severity": "major"})
    versions = [
        VersionSnapshot(version=0, plan=plan, hard_issues=[time_issue()], review=audited(100)),
        VersionSnapshot(version=1, plan=plan, hard_issues=[major], review=audited(95)),
        VersionSnapshot(version=2, plan=plan, review=audited(80)),
        VersionSnapshot(version=3, plan=plan, review=audited(90)),
        VersionSnapshot(version=4, plan=plan),
    ]
    assert graph.choose_reviewed_version(versions).version == 3
    with pytest.raises(ValueError, match="reviewed"):
        graph.choose_reviewed_version(versions[-1:])


def test_run_graph_propagates_dataset_hash_and_prompt_version_v3(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    llm = install_mocks(monkeypatch, [spec, plan, audited()], lambda *_: [])
    result = graph.run_graph(state)

    assert result.metadata is not None
    assert result.metadata.prompt_version == PROMPT_VERSION_TAG
    assert result.metadata.dataset_hash
    assert all(call.dataset_hash == result.metadata.dataset_hash for call in llm.calls)
    assert all(call.prompt_version.endswith(f"-{PROMPT_VERSION_TAG}") for call in llm.calls)


def test_run_graph_90min_lesson_and_coupled_math_repair(monkeypatch, workflow_inputs):
    state, _, base_plan = workflow_inputs
    syllabus = ingest.load_syllabus(ingest.DEFAULT_SYLLABUS_PATH)
    objectives = [obj.model_copy(update={"status": "confirmed"}) for obj in syllabus["B16"].objectives]
    syllabus["B16"] = syllabus["B16"].model_copy(update={"objectives": objectives})

    profile_90 = base_plan.profile.model_copy(update={"duration_min": 90})
    spec_90 = graph.CurriculumSpec(
        lesson_id="B16",
        title=base_plan.title,
        periods=2,
        duration_min=90,
        buffer_min=9,
        confirmed_objectives=objectives,
        allowed_chunk_ids=sorted(state.context.all_chunk_ids()),
        time_allocation={"warmup": 10, "theory": 25, "practice": 35, "review": 11},
    )
    activities_90 = [
        base_plan.activities[0].model_copy(update={"minutes": 10}),
        base_plan.activities[1].model_copy(update={"minutes": 25}),
        base_plan.activities[2].model_copy(update={"minutes": 35}),
        base_plan.activities[3].model_copy(update={"minutes": 11}),
    ]
    practice = activities_90[2]
    support, *rest = practice.tiers
    wrong_support = support.model_copy(update={
        "answer": "Đỉnh I(-2; -1).",
        "verification": support.verification.model_copy(update={"expected_x": -2}),
    })
    draft_90 = base_plan.model_copy(update={
        "profile": profile_90,
        "buffer_min": 9,
        "activities": [activities_90[0], activities_90[1], practice.model_copy(update={"tiers": [wrong_support, *rest]}), activities_90[3]],
    })
    patch_90 = PlanPatch(patches=[
        ActivityPatch(activity_id="practice", tiers=[support, *rest]),
    ])

    install_mocks(monkeypatch, [spec_90, draft_90, audited(), patch_90, audited()], None)
    state_90 = GraphState(
        request=RoutingRequest(mode="create", lesson_id="B16", profile=profile_90),
        profile=profile_90,
        context=state.context,
    )
    result = graph.run_graph(state_90)

    assert result.status == "VERIFIED", result.hard_issues
    assert result.plan is not None
    assert result.plan.buffer_min == 9
    assert len(result.plan.pivot_rules) >= 2
    assert result.history[0].math_results[0].status == "FAIL"
    assert all(item.status == "PASS" for item in result.math_results)


def test_run_graph_forwards_teacher_natural_request_to_curriculum_and_designer(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    llm = install_mocks(monkeypatch, [spec, plan, audited()], lambda *_: [])
    custom_state = state.model_copy(update={
        "request": RoutingRequest(mode="create", lesson_id="B16", text="Ưu tiên ví dụ thực tế về parabol"),
    })

    result = graph.run_graph(custom_state)

    assert result.status == "VERIFIED"
    curriculum_payload = json.loads(llm.calls[0].user_prompt)
    designer_payload = json.loads(llm.calls[1].user_prompt)
    assert curriculum_payload["teacher_request"] == "Ưu tiên ví dụ thực tế về parabol"
    assert designer_payload["teacher_request"] == "Ưu tiên ví dụ thực tế về parabol"


def cite_missing_chunk(plan, chunk_id="T2_B16_DEF99"):
    practice = plan.activities[2]
    bad = practice.model_copy(update={"source_chunk_ids": [*practice.source_chunk_ids, chunk_id]})
    return plan.model_copy(update={"activities": [*plan.activities[:2], bad, *plan.activities[3:]]})


def test_fabricated_citation_is_removed_without_llm_patch(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    llm = install_mocks(monkeypatch, [spec, cite_missing_chunk(plan), audited(), audited()], None)

    result = graph.run_graph(state)

    assert [call.schema_name for call in llm.calls] == [
        "CurriculumSpec", "LessonPlan", "TeachingDetails", "IndependentSolutions", "AnswerComparison", "ReviewResult", "IndependentSolutions", "AnswerComparison", "ReviewResult",
    ]
    assert any(issue.code == "CITATION_NOT_FOUND" for issue in result.history[0].hard_issues)
    assert result.plan.activities[2].source_chunk_ids == plan.activities[2].source_chunk_ids
    assert result.plan.parent_id == result.history[0].plan.id and result.plan.version == 1
    assert any("T2_B16_DEF99" in warning for warning in result.plan.warnings)
    assert result.status == "VERIFIED", result.hard_issues


def test_citation_cleanup_survives_a_failed_llm_patch(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    bad = cite_missing_chunk(plan).model_copy(update={"buffer_min": 5})
    too_long = bad.activities[2].model_copy(update={"minutes": 60})
    bad = bad.model_copy(update={"activities": [*bad.activities[:2], too_long, *bad.activities[3:]]})
    responses = [spec, bad, audited(), LLMError("api_error", status_code=429), audited(), LLMError("api_error"), audited()]
    install_mocks(monkeypatch, responses, None)

    result = graph.run_graph(state)

    assert result.status == "NEEDS_REVIEW"
    assert "T2_B16_DEF99" not in result.plan.activities[2].source_chunk_ids
    assert any("TIME_BUDGET_EXCEEDED" in warning for warning in result.plan.warnings)


def test_minor_findings_stay_visible_on_a_verified_plan(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    minor = Issue(severity="minor", code="MATH_VERIFICATION_UNSUPPORTED", evidence="Câu mở.", suggestion="Soát lại.")
    install_mocks(monkeypatch, [spec, plan, audited()], lambda *_: [minor])

    result = graph.run_graph(state)

    assert result.status == "VERIFIED"
    assert any("MATH_VERIFICATION_UNSUPPORTED" in warning for warning in result.plan.warnings)


@pytest.mark.parametrize("math_results", [
    (), (MathVerificationResult(status="UNSUPPORTED", problem_type="unsupported"),),
])
def test_plan_without_any_sympy_pass_is_not_verified(monkeypatch, workflow_inputs, math_results):
    state, spec, plan = workflow_inputs
    install_mocks(monkeypatch, [spec, plan, audited()], lambda *_: [], math_results)
    assert graph.run_graph(state).status == "NEEDS_REVIEW"


def test_demo_plan_fits_its_own_time_budget():
    for minutes in (30, 45, 90, 120):
        profile = graph.ClassroomProfile(
            duration_min=minutes, class_size=40, support_pct=30, standard_pct=50, extension_pct=20,
        )
        plan = graph.build_demo_plan(profile)
        assert sum(activity.minutes for activity in plan.activities) + plan.buffer_min == minutes
        assert not [issue for issue in validators.run_validators(plan) if issue.code.startswith(("TIME", "INSUFF"))]
