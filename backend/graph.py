"""Lesson generation, review and repair workflow, and the B16 demo."""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from contextlib import closing
from functools import lru_cache
from time import perf_counter
from typing import TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from . import validators
from .agents import coach, critic, curriculum, designer
from .agents._shared import PROMPT_VERSION_TAG, dataset_hash_context, scope_context, teacher_request_context
from .llm_client import LLMError, StructuredLLMClient, get_llm_client
from .patching import INVALID_CITATION_CODES, drop_invalid_citations, merge_allowed_fields
from .quality_gate import decide_review_status, finding_warnings, is_blocked, unchecked_answers_warning
from .schemas import (
    Activity,
    ClassroomProfile,
    CurriculumSpec,
    GraphState,
    Issue,
    LessonPlan,
    ReviewResult,
    RunMetadata,
    SyllabusObjective,
    TokenUsage,
    VersionSnapshot,
)

LESSON_TITLE = "Hàm số bậc hai"
LESSON_SOURCE = "Toán 10 · Kết nối tri thức · Tập 2 · Chương VI · Bài 16"
MAX_REPAIR_ATTEMPTS = 2
logger = logging.getLogger(__name__)
WORKFLOW_ERRORS = (ValueError, KeyError, OSError, RuntimeError)


class _Flow(TypedDict):
    state: GraphState
    parent: LessonPlan | None
    failure: Issue | None


class _Runtime(TypedDict):
    llm: StructuredLLMClient


class _MissingObjectives(ValueError):
    """The lesson needs objectives supplied by the teacher before drafting."""


def _resolve_dataset_hash(state: GraphState) -> str:
    if state.metadata and state.metadata.dataset_hash:
        return state.metadata.dataset_hash
    try:
        from .ingest import compute_dataset_hash

        return compute_dataset_hash()
    except OSError:
        return ""


def run_graph(state: GraphState) -> GraphState:
    """Run the lesson workflow with one client and keep its reviewed snapshots."""
    started = perf_counter()
    dataset_hash = _resolve_dataset_hash(state)
    initial = state.model_copy(update={
        "history": [], "attempt": 0, "status": "RUNNING",
        "hard_issues": [], "math_results": [], "review": None, "token_usage": TokenUsage(),
    })
    try:
        client = get_llm_client()
    except LLMError as error:
        return _finish({"state": initial, "parent": None, "failure": _failure("LLM", error)})["state"]

    with (
        closing(client),
        dataset_hash_context(dataset_hash or None),
        teacher_request_context(state.request.text),
    ):
        result = _workflow().invoke(
            {"state": initial, "parent": None, "failure": None},
            context={"llm": client},
        )["state"]
        usage = getattr(client, "token_usage", TokenUsage())
        settings = getattr(client, "settings", None)
    metadata = (state.metadata or RunMetadata(run_id=uuid4().hex)).model_copy(update={
        "model": getattr(settings, "model", "") or (state.metadata.model if state.metadata else ""),
        "prompt_version": PROMPT_VERSION_TAG,
        "dataset_hash": dataset_hash,
        "latency_ms": round((perf_counter() - started) * 1000),
        "token_usage": usage,
    })
    return result.model_copy(update={"metadata": metadata, "token_usage": usage})


def choose_reviewed_version(versions: Sequence[VersionSnapshot]) -> VersionSnapshot:
    """Select the best reviewed snapshot (no hard/critical -> fewest major -> higher quality)."""
    reviewed = [snapshot for snapshot in versions if snapshot.review is not None]
    if not reviewed:
        raise ValueError("At least one reviewed version is required.")
    return min(reviewed, key=_rank)


def _rank(snapshot: VersionSnapshot) -> tuple[bool, int, float, int]:
    review = snapshot.review
    assert review is not None
    major = {
        (issue.code, issue.activity_id, issue.field_path)
        for issue in (*snapshot.hard_issues, *review.issues) if issue.severity == "major"
    }
    return is_blocked(snapshot.hard_issues, review), len(major), -review.quality_score, -snapshot.version


def _failure(stage: str, error: Exception) -> Issue:
    logger.warning("Lesson workflow %s failed (%s)", stage, type(error).__name__)
    if isinstance(error, _MissingObjectives):
        return Issue(
            code="OBJECTIVES_REQUIRED",
            severity="critical",
            field_path="objectives",
            evidence="Đề cương chưa có mục tiêu cho bài đã chọn.",
            suggestion="Nhập mục tiêu bài học đã xác nhận rồi tạo giáo án.",
        )
    return Issue(
        code=f"WORKFLOW_{stage}",
        severity="critical",
        evidence=f"Không hoàn tất được bước {stage}.",
        suggestion="Kiểm tra cấu hình hoặc chạy lại. Nếu có bản đã đánh giá, dùng bản đó để rà soát.",
    )


def _syllabus_spec(state: GraphState, llm: StructuredLLMClient) -> CurriculumSpec:
    from .ingest import DEFAULT_SYLLABUS_PATH, load_syllabus

    context = state.context
    assert context is not None
    syllabus = load_syllabus(DEFAULT_SYLLABUS_PATH)[context.lesson_id]
    if not state.request.objectives:
        objectives = [objective for objective in syllabus.objectives if objective.status == "confirmed"]
        if not objectives:
            objectives = [objective for objective in syllabus.objectives if objective.status == "reviewed"]
        if not objectives:
            objectives = list(syllabus.objectives)
    else:
        by_text = {objective.text: objective for objective in syllabus.objectives}
        objectives = []
        for index, text in enumerate(dict.fromkeys(state.request.objectives), start=1):
            objective = by_text.get(text)
            if objective is None:
                objective = SyllabusObjective(id=f"{context.lesson_id}_CUSTOM_{index}", text=text, status="confirmed")
            objectives.append(objective.model_copy(update={"status": "confirmed"}))
    if not objectives:
        raise _MissingObjectives
    spec = curriculum.build_curriculum_spec(context, state.profile, objectives, llm=llm)
    return spec.model_copy(update={
        "title": syllabus.title,
        "forbidden_concepts": list(dict.fromkeys([*syllabus.forbidden_future_concepts, *spec.forbidden_concepts])),
    })


def _prepare(state: GraphState, llm: StructuredLLMClient) -> GraphState:
    from .retrieval import retrieve_context

    profile = state.request.profile or state.profile
    profile_changed = profile != state.profile or (state.plan is not None and profile != state.plan.profile)
    lesson_id = state.request.lesson_id
    if lesson_id is None and state.context is not None:
        lesson_id = state.context.lesson_id
    if lesson_id is None and state.spec is not None:
        lesson_id = state.spec.lesson_id
    if lesson_id is None and state.plan is not None:
        lesson_id = state.plan.lesson_id
    if lesson_id is None:
        raise ValueError("A lesson ID is required to generate a plan.")
    context = state.context
    if context is None or context.lesson_id != lesson_id or profile_changed:
        context = retrieve_context(lesson_id, profile)
    context = scope_context(context)
    state = state.model_copy(update={
        "context": context, "profile": profile, "retrieved_context_ids": sorted(context.all_chunk_ids()),
    })

    spec = state.spec
    requested_objectives = state.request.objectives
    requested_objectives = list(dict.fromkeys(requested_objectives)) if requested_objectives else None
    if (
        spec is None or not spec.confirmed_objectives or spec.lesson_id != lesson_id
        or spec.duration_min != profile.duration_min or profile_changed
        or (requested_objectives is not None and requested_objectives != [
            objective.text for objective in spec.confirmed_objectives
        ])
    ):
        spec = _syllabus_spec(state, llm)
    spec = spec.model_copy(update={"allowed_chunk_ids": sorted(set(spec.allowed_chunk_ids) & context.all_chunk_ids())})

    plan = state.plan
    if (
        plan is None or not plan.objectives or plan.lesson_id != lesson_id or plan.profile != profile
        or (requested_objectives is not None and requested_objectives != plan.objectives)
    ):
        draft = designer.draft_lesson_plan(spec, context, profile, llm=llm)
        draft = coach.coach_lesson_plan(draft, spec, context, llm=llm)
        if plan is not None:
            draft = draft.model_copy(update={"version": plan.version + 1, "parent_id": plan.id})
        plan = draft
    return state.model_copy(update={"spec": spec, "plan": plan})


def _diff(parent: LessonPlan | None, plan: LessonPlan) -> tuple[list[str], list[str]]:
    if parent is None:
        return [], []
    old = {activity.id: activity for activity in parent.activities}
    new = {activity.id: activity for activity in plan.activities}
    changed = [target for target in dict.fromkeys([*old, *new]) if old.get(target) != new.get(target)]
    summary = [f"Hoạt động {target}: đã thay đổi" for target in changed]
    before = parent.model_dump(exclude={"activities", "id", "parent_id", "review_status", "version", "warnings"})
    after = plan.model_dump(include=set(before))
    summary.extend(f"Giáo án: cập nhật {field}" for field, value in before.items() if value != after[field])
    return changed, summary


def _review(flow: _Flow, llm: StructuredLLMClient) -> _Flow:
    state = flow["state"]
    plan, spec, context = state.plan, state.spec, state.context
    assert plan is not None and spec is not None and context is not None
    failure = None
    try:
        hard_issues, math_results = validators.run_validators_with_math(plan, spec, context)
    except NotImplementedError:
        failure = Issue(
            code="VALIDATOR_UNAVAILABLE", severity="critical",
            evidence="Chưa có bộ Validator để chạy các kiểm định bắt buộc.",
            suggestion="Tích hợp Validator của TV3 rồi kiểm định lại giáo án.",
        )
        hard_issues = [failure]
        math_results = []
    review = critic.review_lesson_plan(plan, spec, context, hard_issues, llm=llm)
    changed, diff = _diff(flow["parent"], plan)
    snapshot = VersionSnapshot(
        version=plan.version, plan=plan, hard_issues=hard_issues, math_results=math_results, review=review,
        patched_activity_ids=changed, diff_summary=diff,
    )
    return {**flow, "state": state.model_copy(update={"history": [*state.history, snapshot]}), "failure": failure}


def _repair(flow: _Flow, llm: StructuredLLMClient) -> _Flow:
    state = flow["state"]
    last = state.history[-1]
    plan, review, spec, context = last.plan, last.review, state.spec, state.context
    assert review is not None and spec is not None and context is not None
    state = state.model_copy(update={"attempt": state.attempt + 1})

    # Fabricated citations need no LLM: remove them first, then patch whatever is still blocking.
    cleaned, removed = drop_invalid_citations(plan, last.hard_issues, context.all_chunk_ids())
    hard_issues = last.hard_issues
    if removed:
        logger.info("Removed %d invalid citations before repair", len(removed))
        hard_issues = [issue for issue in hard_issues if issue.code not in INVALID_CITATION_CODES]
        if not is_blocked(hard_issues, review.model_copy(update={"blocking_count": 0})):
            return {"state": state.model_copy(update={"plan": cleaned}), "parent": plan, "failure": None}
    try:
        patch = designer.patch_lesson_plan(cleaned, review, hard_issues, llm=llm)
        if patch.requires_replan:
            candidate = designer.redraft_lesson_plan(spec, context, state.profile, [
                *last.hard_issues, *review.issues,
            ], llm=llm)
            candidate = coach.coach_lesson_plan(candidate, spec, context, llm=llm)
        else:
            candidate = merge_allowed_fields(cleaned, patch)
            if candidate is plan:
                raise ValueError("Patch did not change the plan.")
        candidate = candidate.model_copy(update={"version": plan.version + 1, "parent_id": plan.id})
    except WORKFLOW_ERRORS as error:
        if removed:
            _failure("PATCH", error)
            return {"state": state.model_copy(update={"plan": cleaned}), "parent": plan, "failure": None}
        return {**flow, "state": state, "failure": _failure("PATCH", error)}
    return {"state": state.model_copy(update={"plan": candidate}), "parent": plan, "failure": None}


def _polish(flow: _Flow, llm: StructuredLLMClient) -> _Flow:
    """Let the coach finish the version that will be returned."""
    state = flow["state"]
    if not state.history or state.spec is None or state.context is None:
        return flow
    best = choose_reviewed_version(state.history)
    polished = coach.polish_reviewed_plan(
        best, state.spec, state.context, drafted=state.history[0].plan, llm=llm,
    )
    history = [polished if snapshot is best else snapshot for snapshot in state.history]
    return {**flow, "state": state.model_copy(update={"history": history})}


def _finish(flow: _Flow) -> _Flow:
    state, failure = flow["state"], flow["failure"]
    best = choose_reviewed_version(state.history) if state.history else None
    if best is None:
        plan = state.plan
        issues = [failure] if failure else []
        math_results = []
        review = None
        status = "FAILED"
    else:
        plan, issues, review = best.plan, best.hard_issues, best.review
        math_results = best.math_results
        assert review is not None
        status = decide_review_status(plan, issues, review, math_results)

    if plan is not None:
        warnings = list(plan.warnings)
        if status != "VERIFIED":
            warnings.append("Giáo án chưa qua đầy đủ kiểm định và cần giáo viên rà soát.")
        warnings.extend(finding_warnings(
            issues, review.issues if review else [], [failure] if failure is not None else [],
        ))
        if review is not None:
            warnings.extend(unchecked_answers_warning(plan, review))
        if state.spec and any(obj.status != "confirmed" for obj in state.spec.confirmed_objectives):
            warnings.append("Đang dùng mục tiêu tạm từ đề cương. Giáo viên cần xác nhận mục tiêu trước khi dùng giáo án.")
            if status == "VERIFIED":
                status = "NEEDS_REVIEW"
        plan = plan.model_copy(update={
            "review_status": "VERIFIED" if status == "VERIFIED" else "NEEDS_REVIEW",
            "warnings": list(dict.fromkeys(warnings)),
        }, deep=True)
    return {**flow, "state": state.model_copy(update={
        "plan": plan, "hard_issues": issues, "math_results": math_results, "review": review, "status": status,
    })}


@lru_cache(maxsize=1)
def _workflow():
    def prepare(flow: _Flow, runtime: Runtime[_Runtime]) -> _Flow:
        try:
            previous = flow["state"].plan
            prepared = _prepare(flow["state"], runtime.context["llm"])
            assert prepared.plan is not None
            parent = previous if previous is not None and prepared.plan.id != previous.id else None
            return {**flow, "state": prepared, "parent": parent}
        except WORKFLOW_ERRORS as error:
            return {**flow, "failure": _failure("DRAFT", error)}

    def review(flow: _Flow, runtime: Runtime[_Runtime]) -> _Flow:
        try:
            return _review(flow, runtime.context["llm"])
        except WORKFLOW_ERRORS as error:
            return {**flow, "failure": _failure("REVIEW", error)}

    def repair(flow: _Flow, runtime: Runtime[_Runtime]) -> _Flow:
        return _repair(flow, runtime.context["llm"])

    def polish(flow: _Flow, runtime: Runtime[_Runtime]) -> _Flow:
        try:
            return _polish(flow, runtime.context["llm"])
        except WORKFLOW_ERRORS as error:
            logger.warning("Final teaching pass was skipped (%s)", type(error).__name__)
            return flow

    def after_review(flow: _Flow) -> str:
        state = flow["state"]
        if flow["failure"] is not None or state.attempt >= MAX_REPAIR_ATTEMPTS:
            return "polish"
        last = state.history[-1]
        assert last.review is not None
        return "repair" if is_blocked(last.hard_issues, last.review) else "polish"

    def after_draft(flow: _Flow) -> str:
        return "review" if flow["failure"] is None else "finish"

    def _after_repair(flow: _Flow) -> str:
        return "review" if flow["failure"] is None else "polish"

    graph = StateGraph(_Flow, context_schema=_Runtime)
    graph.add_node("prepare", prepare)
    graph.add_node("review", review)
    graph.add_node("repair", repair)
    graph.add_node("polish", polish)
    graph.add_node("finish", _finish)
    graph.add_edge(START, "prepare")
    graph.add_conditional_edges("prepare", after_draft, ["review", "finish"])
    graph.add_conditional_edges("review", after_review, ["repair", "polish"])
    graph.add_conditional_edges("repair", _after_repair, ["review", "polish"])
    graph.add_edge("polish", "finish")
    graph.add_edge("finish", END)
    return graph.compile()


def build_demo_plan(profile: ClassroomProfile, *, sample: bool = False) -> LessonPlan:
    """Build the curated B16 demo using the classroom settings."""
    buffer_min = math.ceil(0.1 * profile.duration_min)
    warmup = profile.duration_min // 9
    theory = profile.duration_min * 4 // 15
    practice = profile.duration_min * 4 // 9 - buffer_min
    review = profile.duration_min - warmup - theory - practice - buffer_min
    equipment = profile.equipment.strip() or "bảng lớp"
    warmup_notes = f"Dùng {equipment.lower()} để minh họa dạng parabol. Học sinh dự đoán đỉnh và chiều mở."
    if profile.learning_gap.strip():
        warmup_notes += f" Ôn nhanh nội dung lớp còn vướng: {profile.learning_gap.strip()}."

    return LessonPlan(
        id="sample" if sample else uuid4().hex,
        lesson_id="B16",
        title=LESSON_TITLE,
        source=LESSON_SOURCE,
        profile=profile,
        objectives=[
            "Xác định tọa độ đỉnh và trục đối xứng của một parabol.",
            "Nhận biết chiều mở từ dấu của hệ số a và phác họa đồ thị.",
        ],
        activities=[
            Activity(
                id="warmup",
                phase="Khởi động",
                title="Nhận diện parabol",
                minutes=warmup,
                description=warmup_notes,
            ),
            Activity(
                id="theory",
                phase="Hình thành kiến thức",
                title="Khám phá đỉnh và trục đối xứng",
                minutes=theory,
                description=(
                    "So sánh bảng giá trị ở hai phía của đỉnh. Từ dạng y = a(x − h)² + k, "
                    "xác định đỉnh (h, k) và trục x = h."
                ),
            ),
            Activity(
                id="practice",
                phase="Luyện tập phân hóa",
                title="Một đồ thị, ba mức thực hành",
                minutes=practice,
                description=(
                    "Cả lớp làm việc với y = x² − 4x + 3. Phân phối phiếu theo hồ sơ lớp: "
                    f"hỗ trợ {profile.support_pct}%, tiêu chuẩn {profile.standard_pct}%, "
                    f"mở rộng {profile.extension_pct}%."
                ),
            ),
            Activity(
                id="review",
                phase="Vận dụng & củng cố",
                title="Giải thích chiều mở của đồ thị",
                minutes=review,
                description=(
                    f"Mỗi học sinh trong lớp {profile.class_size} em viết một câu giải thích chiều mở dựa vào dấu của a. "
                    "Giáo viên chọn một số câu trả lời để chữa chung."
                ),
            ),
        ],
        worksheet=[
            "Hỗ trợ — Điền bảng giá trị tại x = 0, 1, 2, 3, 4. Dùng giá trị nhỏ nhất để tìm đỉnh.",
            "Tiêu chuẩn — Viết y = x² − 4x + 3 dưới dạng bình phương, tìm đỉnh và trục đối xứng.",
            "Mở rộng — So sánh đỉnh và chiều mở của đồ thị đã cho với đồ thị y = −(x − 2)² − 1.",
        ],
        answer=(
            "Vì y = (x − 2)² − 1 nên đỉnh là (2, −1), trục đối xứng là x = 2 và parabol mở lên. "
            "Đồ thị mở rộng có cùng đỉnh, cùng trục và mở xuống."
        ),
        pivot_rules=[
            "Nếu lớp chậm tiến độ: dùng 5 phút đệm hoặc ưu tiên hoàn thành câu Hỗ trợ trước khi chốt đỉnh.",
            "Nếu lớp làm nhanh: giao thêm câu Mở rộng so sánh dịch chuyển đồ thị parabol.",
        ],
        buffer_min=buffer_min,
        warnings=[] if sample else ["Giáo án mẫu dựng sẵn cho Bài 16, chưa chạy AI và chưa qua kiểm định."],
    )
