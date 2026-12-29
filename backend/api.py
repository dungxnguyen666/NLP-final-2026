"""Serve the React workspace and its same-origin JSON API (TV4 Week 2)."""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from time import perf_counter
from typing import Annotated, Any, Literal
from unicodedata import normalize
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from . import validators
from .agents import critic, designer
from .answer_check import plan_questions, settle_answers
from .bloom import BLOOM_MOET_NOTE, build_bloom_matrix, build_bloom_rubric, group_objectives_by_level
from .diagnostic import calibrate_classroom_profile, generate_diagnostic_quiz
from .exporter import (
    build_export_filename,
    export_markdown,
    export_plan,
    load_chunk_lookup,
)
from .graph import build_demo_plan, run_graph
from .ingest import DEFAULT_SYLLABUS_PATH, load_syllabus
from .llm_client import LLMClient, LLMError, LLMSettings
from .patching import merge_allowed_fields
from .privacy import personal_data_message
from .qa import (
    ABSTAIN_FALLBACK_MESSAGE,
    _build_history_retrieval_query,
    _detect_out_of_scope_reason,
    answer_demo_question,
    answer_qa,
    answer_qa_with_history,
    qa_llm_override,
)
from .quality_gate import decide_review_status, finding_warnings, unchecked_answers_warning
from .retrieval import full_scope_context, get_default_retriever, retrieve_context
from .router import RequestRouter
from .schemas import (
    Activity,
    ActivityPatch,
    BloomAssessmentItem,
    ChatCitation,
    ClassroomProfile,
    CurriculumSpec,
    DiagnosticCalibrationRequest,
    DiagnosticCalibrationResult,
    DiagnosticQuiz,
    GraphState,
    Issue,
    LessonPlan,
    LessonSyllabus,
    Question,
    ReviewResult,
    RouteDecision,
    RoutingRequest,
    RunMetadata,
    SyllabusObjective,
    TextbookChunk,
    TierTask,
    TokenUsage,
    VersionSnapshot,
)
from .storage import PlanHistory
from .student_safety import student_edition

FRONTEND_DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"
logger = logging.getLogger(__name__)
OFFLINE_PLAN_WARNING = (
    "Bản khung offline: hệ thống chưa kết nối AI nên phần đáp án chỉ là hướng dẫn chung, chưa phải lời giải. "
    "Bản này chưa qua Critic và SymPy."
)
MANUAL_EDIT_WARNING = "Giáo viên đã sửa tay sau lần kiểm định gần nhất; Critic chưa đọc lại bản này."


class CreatePlanRequest(ClassroomProfile):
    """Backwards-compatible plan creation payload supporting all 16 lessons + 6 reviews."""

    lesson_id: str | None = None
    objectives: list[str] | None = None
    natural_request: str | None = Field(default=None, max_length=1000)


class ChatEditRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    activity_id: str | None = None
    lesson_id: str | None = None
    objectives: list[str] | None = None
    profile: ClassroomProfile | None = None
    whole_plan: bool = False
    exit_ticket: bool = False
    confirm_replan: bool = False


class PlanManualEdit(BaseModel):
    """Partial plan-level inline edit payload from the live DOCX preview editor."""

    title: str | None = None
    objectives: list[str] | None = None
    shared_core_task: str | None = None
    answer: str | None = None
    pivot_rules: list[str] | None = None
    exit_ticket: list[BloomAssessmentItem] | None = None


class FlaggedPlace(BaseModel):
    """One place of the check list, named the way the page anchors it, with the note the teacher sees there."""

    place: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=3000)
    # Nothing is known to be wrong here; the AI only has to check the present text.
    recheck_only: bool = False
    # The AI has just corrected this place and it is still wrong.
    second_try: bool = False


class FixFlaggedRequest(BaseModel):
    places: list[FlaggedPlace] = Field(min_length=1, max_length=30)


class FixFlaggedResponse(BaseModel):
    message: str = ""
    plan: LessonPlan | None = None
    snapshot: VersionSnapshot | None = None


class ChatEditResponse(BaseModel):
    action: Literal["edit_activity", "replan", "clarify"]
    activity_id: str | None = None
    requires_confirmation: bool = False
    message: str
    decision: RouteDecision
    plan: LessonPlan | None = None
    snapshot: VersionSnapshot | None = None


class QATurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class QARequest(Question):
    """Backwards-compatible Q&A payload extending Question with optional multi-turn history."""

    history: list[QATurn] = Field(default_factory=list, max_length=12)


def _normalize_ascii(text: str) -> str:
    return "".join(
        ch for ch in normalize("NFD", text.lower().replace("đ", "d")) if ch.isascii()
    )


def _reject_personal_data(*texts: str | None) -> None:
    """Stop identifiable student data before it is stored or sent to an external LLM."""
    message = personal_data_message(texts)
    if message is not None:
        raise HTTPException(status_code=422, detail=message)


def _profile_texts(profile: ClassroomProfile | None) -> list[str]:
    if profile is None:
        return []
    return [profile.learning_gap, *profile.learning_gaps, profile.equipment, *profile.equipment_items]


def _load_syllabus_map() -> dict[str, LessonSyllabus]:
    try:
        return load_syllabus(DEFAULT_SYLLABUS_PATH)
    except Exception as exc:
        logger.warning("Could not load syllabus index: %s", exc)
        return {}


def _load_chunk_map() -> dict[str, TextbookChunk]:
    try:
        return load_chunk_lookup()
    except Exception as exc:
        logger.warning("Could not load chunk lookup: %s", exc)
        return {}


class ActivityEdit(ActivityPatch):
    """A teacher's edit from the web page. The title is kept out of ActivityPatch, which is also an LLM reply format."""

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)] | None = None


def _apply_activity_patch(plan: LessonPlan, activity_id: str, patch: ActivityPatch) -> LessonPlan:
    """Apply an ActivityPatch strictly to ``activity_id`` without mutating other activities."""
    if not any(activity.id == activity_id for activity in plan.activities):
        raise KeyError(activity_id)
    patch_fields = (patch.model_fields_set - {"activity_id"}) or (
        set(type(patch).model_fields) - {"activity_id"}
    )
    updates = {
        field: getattr(patch, field)
        for field in patch_fields
        if getattr(patch, field) is not None
    }
    if not updates:
        raise ValueError("ActivityPatch must include at least one non-null field.")

    new_activities = [
        activity.model_copy(update=updates) if activity.id == activity_id else activity
        for activity in plan.activities
    ]
    return plan.model_copy(
        update={
            "id": uuid4().hex,
            "parent_id": plan.id,
            "activities": new_activities,
            # The previous verdict described different content.
            "review_status": "DRAFT",
        }
    )


def _snapshot_after_manual_edit(
    sid: str,
    plan: LessonPlan,
    activity_id: str | None = None,
    diff_summary: list[str] | None = None,
) -> VersionSnapshot:
    """Save an unreviewed edit as DRAFT together with fresh deterministic findings (no LLM call)."""
    spec = context = None
    syllabus_map = _load_syllabus_map()
    if plan.lesson_id and plan.lesson_id in syllabus_map:
        context = full_scope_context(
            plan.lesson_id,
            plan.profile,
            syllabus=syllabus_map,
            chunks=list(_load_chunk_map().values()),
        )
        spec = _build_local_edit_spec(plan, context)
    hard_issues, math_results = validators.run_validators_with_math(plan, spec, context)
    next_version = max((p.version for p in history.list(sid)), default=0) + 1
    draft = plan.model_copy(update={
        "version": next_version,
        "review_status": "DRAFT",
        "warnings": [MANUAL_EDIT_WARNING, *finding_warnings(hard_issues)],
    })
    return history.save_version(sid, VersionSnapshot(
        version=next_version,
        plan=draft,
        hard_issues=hard_issues,
        math_results=math_results,
        patched_activity_ids=[activity_id] if activity_id else [],
        diff_summary=diff_summary or [],
    ))


def _build_grounded_plan(
    profile: ClassroomProfile,
    *,
    lesson_id: str | None = None,
    custom_objectives: list[str] | None = None,
    natural_request: str | None = None,
) -> LessonPlan:
    """Build a syllabus & RAG-grounded 3-tier lesson plan for any supported lesson."""
    target_lesson_id = (lesson_id or "B16").strip()
    syllabus_map = _load_syllabus_map()
    entry = syllabus_map.get(target_lesson_id)

    if entry is None:
        if lesson_id is not None:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy bài học '{target_lesson_id}'.")
        return build_demo_plan(profile)

    # Retrieve strictly scoped context (zero future leakage)
    try:
        ctx = retrieve_context(target_lesson_id, profile=profile)
        lesson_chunks = list(ctx.current_lesson_chunks)
        bg_chunks = list(ctx.background_chunks)
    except Exception as exc:
        logger.warning("Fallback retrieval for %s: %s", target_lesson_id, exc)
        lesson_chunks = []
        bg_chunks = []

    all_chunk_ids = [c.chunk_id for c in [*lesson_chunks, *bg_chunks]]
    def_chunks = [c for c in lesson_chunks if c.block_type in ("definition", "theorem", "review_note")]
    ex_chunks = [c for c in lesson_chunks if c.block_type in ("worked_example", "activity", "exercise")]
    primary_excerpt = (def_chunks[0].content_md if def_chunks else (lesson_chunks[0].content_md if lesson_chunks else entry.title))
    example_excerpt = (ex_chunks[0].content_md if ex_chunks else primary_excerpt)
    bg_ids = [c.chunk_id for c in bg_chunks[:2]] or all_chunk_ids[:1]
    theory_ids = [c.chunk_id for c in def_chunks[:2]] or all_chunk_ids[:2]
    practice_ids = [c.chunk_id for c in ex_chunks[:2]] or all_chunk_ids[:2]
    review_ids = [c.chunk_id for c in ex_chunks[-1:]] or all_chunk_ids[-1:]

    # Activities plus the 10% buffer add up to exactly ClassroomProfile.duration_min
    buffer_min = math.ceil(0.1 * profile.duration_min)
    warmup = max(5, profile.duration_min // 9)
    theory = max(8, profile.duration_min * 4 // 15)
    review = max(5, profile.duration_min // 5 - 1)
    practice = profile.duration_min - buffer_min - warmup - theory - review
    equipment = ", ".join(profile.effective_equipment) if profile.effective_equipment else "Bảng lớp"
    gaps = profile.effective_learning_gaps
    gap_text = "; ".join(gaps) if gaps else (entry.prerequisite_concepts[0] if entry.prerequisite_concepts else "")
    objectives_texts = (
        [obj.strip() for obj in custom_objectives if obj.strip()]
        if custom_objectives
        else [obj.text for obj in entry.objectives]
    )
    objective_ids = [obj.id for obj in entry.objectives]
    lesson_label = entry.title if entry.lesson_id.endswith("_REV") else f"Bài {entry.lesson_order}"
    source_line = f"Toán 10 · Kết nối tri thức · Tập {entry.volume} · Chương {entry.chapter} · {lesson_label}"

    shared_core = f"Cả lớp cùng vận dụng trọng tâm '{entry.title}' để giải quyết nhiệm vụ cốt lõi bám sát SGK ({source_line})."
    if natural_request and natural_request.strip():
        shared_core += f" Lưu ý yêu cầu giáo viên: {natural_request.strip()}"

    misconception_note = (
        entry.common_misconceptions[0]
        if entry.common_misconceptions
        else "Kiểm tra kỹ điều kiện áp dụng và dấu của phép toán."
    )

    tiers = [
        TierTask(
            tier="support",
            bloom_level="understand",
            task=(
                f"Câu 1 [Nhận biết]: Nêu công thức hoặc kiến thức nền cần nhớ cho bài '{entry.title}'.\n"
                f"Câu 2 [Thông hiểu]: Dựa vào khung mẫu SGK, áp dụng trực tiếp từng bước gợi ý và kiểm tra lỗi thường gặp ({misconception_note})."
            ),
            hints=[
                f"Ôn lại kiến thức nền: {gap_text or 'khái niệm mở đầu trong SGK'}.",
                f"Tránh lỗi sai phổ biến: {misconception_note}",
            ],
            expected_product=f"Hoàn thành đúng các bước cơ bản của bài toán trọng tâm trong '{entry.title}'.",
            answer=(
                f"Câu 1: Nêu đúng công thức/khái niệm nền từ nguồn {', '.join(theory_ids) or entry.lesson_id}.\n"
                f"Câu 2: Áp dụng trực tiếp quy trình từng bước từ ví dụ mẫu SGK ({', '.join(practice_ids) or entry.lesson_id})."
            ),
            source_chunk_ids=practice_ids[:2],
        ),
        TierTask(
            tier="standard",
            bloom_level="apply",
            task=(
                f"Câu 1 [Thông hiểu]: Giải thích ngắn gọn điều kiện áp dụng công thức chính của bài '{entry.title}'.\n"
                f"Câu 2 [Vận dụng]: Tự lập luận và giải bài tập chuẩn mực của '{entry.title}' theo yêu cầu cần đạt, trình bày rõ các bước biến đổi."
            ),
            hints=[f"Đối chiếu với ví dụ mẫu SGK ({', '.join(practice_ids) or entry.lesson_id})."],
            expected_product=f"Bài giải hoàn chỉnh, đúng quy trình và kí hiệu toán học cho '{entry.title}'.",
            answer=(
                f"Câu 1: Nêu đúng điều kiện và ký hiệu trong bài '{entry.title}'.\n"
                f"Câu 2: Trình bày đầy đủ điều kiện, công thức và kết luận khớp ví dụ mẫu SGK ({', '.join(practice_ids) or entry.lesson_id})."
            ),
            source_chunk_ids=practice_ids[:2],
        ),
        TierTask(
            tier="extension",
            bloom_level="analyze",
            task=(
                f"Câu 1 [Vận dụng]: Giải biến thể bài toán trong phạm vi '{entry.title}' với dữ kiện tổng hợp.\n"
                f"Câu 2 [Phân tích]: Nhận xét điều kiện ảnh hưởng đến kết quả và kiểm tra tính hợp lý (không dùng kiến thức vượt chương trình)."
            ),
            hints=[
                "Chỉ sử dụng kiến thức trong phạm vi Toán 10 KNTT đã học.",
                f"Không sử dụng khái niệm vượt khung: {', '.join(entry.forbidden_future_concepts[:2]) or 'kiến thức lớp trên'}.",
            ],
            expected_product=f"Lời giải mở rộng chặt chẽ kèm nhận xét tổng quát cho '{entry.title}'.",
            answer=(
                f"Câu 1: Mở rộng biến thể trong đúng phạm vi bài học '{entry.title}'.\n"
                "Câu 2: Phân tích điều kiện hợp lý và đối chiếu kết quả với nhiệm vụ chung."
            ),
            source_chunk_ids=practice_ids[:2],
        ),
    ]

    exit_ticket = [
        BloomAssessmentItem(
            id="ET1",
            bloom_level="remember",
            question=f"Nội dung nào thuộc trọng tâm cần nhớ của bài '{entry.title}'?",
            options=[
                f"A. {objectives_texts[0]}",
                "B. Kiến thức đạo hàm lớp 11",
                "C. Tích phân xác định lớp 12",
                "D. Số phức nâng cao",
            ],
            answer=f"A. Đây là mục tiêu trọng tâm trực tiếp của bài '{entry.title}'.",
            misconception_target=gap_text or entry.title,
            source_chunk_ids=theory_ids[:1],
        ),
        BloomAssessmentItem(
            id="ET2",
            bloom_level="understand",
            question=f"Khi giải bài tập về '{entry.title}', lỗi sai nào cần tránh nhất?",
            options=[
                "A. Kiểm tra kỹ điều kiện bài toán trước khi kết luận.",
                f"B. {misconception_note}",
                "C. Đối chiếu lại kết quả bằng ví dụ mẫu SGK.",
                "D. Trình bày rõ từng bước biến đổi.",
            ],
            answer=f"B. Cần tránh lỗi sai phổ biến: {misconception_note}.",
            misconception_target=misconception_note,
            source_chunk_ids=practice_ids[:1],
        ),
        BloomAssessmentItem(
            id="ET3",
            bloom_level="apply",
            question=f"Thứ tự bước làm đúng nhất để hoàn thành bài toán vận dụng trong '{entry.title}' là gì?",
            options=[
                "A. Viết ngay đáp số cuối cùng không cần kiểm tra.",
                "B. Áp dụng công thức ngẫu nhiên ngoài chương trình.",
                "C. Xác định dữ kiện & điều kiện → áp dụng công thức đúng → tính toán → đối chiếu kết luận.",
                "D. Bỏ qua điều kiện dấu và đơn vị.",
            ],
            answer="C. Quy trình chuẩn giúp hạn chế sai sót ở mức Vận dụng.",
            misconception_target=f"Quy trình giải bài '{entry.title}'",
            source_chunk_ids=review_ids[:1],
        ),
    ]

    warmup_desc = f"Dùng {equipment.lower()} khởi động vào bài '{entry.title}'."
    if gap_text:
        warmup_desc += f" Ôn nhanh kiến thức nền: {gap_text}."

    activities = [
        Activity(
            id="warmup",
            phase="Khởi động",
            title=f"Kết nối kiến thức nền — {entry.title}",
            minutes=warmup,
            description=warmup_desc,
            objective_ids=objective_ids[:1],
            source_chunk_ids=bg_ids,
            teacher_action=f"Sử dụng {equipment.lower()} đặt câu hỏi gợi nhớ kiến thức nền ({gap_text or 'đã học'}) để dẫn dắt vào bài mới.",
            student_action="Trả lời nhanh câu hỏi khởi động, nhận diện vấn đề cần giải quyết trong tiết học.",
            expected_product="Học sinh nhớ lại kiến thức tiên quyết và sẵn sàng tiếp cận nội dung mới.",
        ),
        Activity(
            id="theory",
            phase="Hình thành kiến thức",
            title=f"Khám phá nội dung trọng tâm: {entry.title}",
            minutes=theory,
            description=primary_excerpt[:360],
            objective_ids=objective_ids[:2] or objective_ids,
            source_chunk_ids=theory_ids,
            teacher_action=f"Tổ chức hoạt động hình thành khái niệm/công thức từ SGK; nhấn mạnh lỗi hay gặp: {misconception_note}",
            student_action="Thảo luận ví dụ mở đầu, rút ra định nghĩa/công thức trọng tâm và ghi vào vở.",
            expected_product=f"Sơ đồ hoặc bảng tóm tắt kiến thức cốt lõi của '{entry.title}'.",
        ),
        Activity(
            id="practice",
            phase="Luyện tập phân hóa",
            title=f"Shared Core 3 mức — {entry.title}",
            minutes=practice,
            description=(
                f"Cả lớp làm việc song song trong {practice} phút trên cùng nhiệm vụ trọng tâm. "
                f"Phân phối phiếu theo hồ sơ lớp: Hỗ trợ {profile.support_pct}%, Tiêu chuẩn {profile.standard_pct}%, Mở rộng {profile.extension_pct}%."
            ),
            objective_ids=objective_ids,
            source_chunk_ids=practice_ids,
            teacher_action=(
                f"Phát phiếu 3 mức A/B/C; hỗ trợ trực tiếp nhóm A ({profile.support_pct}%), "
                f"quan sát nhóm B ({profile.standard_pct}%) và gợi mở câu hỏi sâu cho nhóm C ({profile.extension_pct}%)."
            ),
            student_action="Hoàn thành phiếu học tập cá nhân theo mức được giao, sau đó đối chiếu điểm chốt kiến thức chung.",
            expected_product=f"Phiếu học tập hoàn chỉnh cho cả 3 mức A/B/C bám sát ví dụ: {example_excerpt[:140]}",
            shared_core=shared_core,
            tiers=tiers,
        ),
        Activity(
            id="review",
            phase="Vận dụng & củng cố",
            title="Chốt kiến thức và kiểm tra nhanh",
            minutes=review,
            description=(
                f"Chữa chung nhiệm vụ trọng tâm cho lớp {profile.class_size} học sinh, "
                f"nhấn mạnh cách tránh lỗi sai: {misconception_note}"
            ),
            objective_ids=objective_ids[-1:],
            source_chunk_ids=review_ids,
            teacher_action="Mời đại diện 3 nhóm A/B/C trình bày nhanh kết quả, chốt quy trình giải và giao nhiệm vụ về nhà.",
            student_action="Đối chiếu bài làm, tự đánh giá mức độ đạt mục tiêu và ghi chú lỗi cần tránh.",
            expected_product="Cả lớp thống nhất được điểm chốt kiến thức và đáp án chung của tiết học.",
        ),
    ]

    worksheet = [
        f"Hỗ trợ — {tiers[0].task}",
        f"Tiêu chuẩn — {tiers[1].task}",
        f"Mở rộng — {tiers[2].task}",
    ]
    overall_answer = (
        f"Đáp án trọng tâm '{entry.title}' ({source_line}): "
        f"bám sát quy trình chuẩn SGK ({', '.join(practice_ids) or entry.lesson_id}) và kiểm tra lại điều kiện để tránh lỗi '{misconception_note}'."
    )
    pivot_rules = [
        f"Nếu nhóm Hỗ trợ gặp vướng ở bước đầu sau 5 phút: dừng 2 phút làm mẫu chung trên {equipment.lower()} và nhắc lại '{gap_text or 'kiến thức nền'}'.",
        "Nếu lớp chậm tiến độ hơn 5 phút: giữ nguyên nhiệm vụ trọng tâm cho nhóm A/B, chuyển ý mở rộng của nhóm C thành bài tập về nhà.",
        "Nếu thiết bị trình chiếu gặp sự cố: chuyển sang trình bày tóm tắt trực tiếp trên bảng lớp kết hợp phiếu in sẵn.",
    ]

    return LessonPlan(
        id=uuid4().hex,
        lesson_id=entry.lesson_id,
        title=entry.title,
        source=source_line,
        profile=profile,
        objectives=objectives_texts,
        activities=activities,
        worksheet=worksheet,
        answer=overall_answer,
        buffer_min=buffer_min,
        shared_core_task=shared_core,
        pivot_rules=pivot_rules,
        exit_ticket=exit_ticket,
        source_chunk_ids=all_chunk_ids,
        review_status="DRAFT",
        warnings=[OFFLINE_PLAN_WARNING],
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        settings = LLMSettings.from_env()
    except LLMError as error:
        logger.warning("Starting without LLM: %s", error.reason)
        settings = None
    client = LLMClient(settings) if settings else None
    app.state.llm_client = client
    app.state.request_router = RequestRouter(client)
    try:
        yield
    finally:
        if client:
            client.close()


app = FastAPI(title="Soạn Toán", lifespan=lifespan)
app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets", check_dir=False), name="assets")

history = PlanHistory()
sample = build_demo_plan(
    ClassroomProfile(
        duration_min=45,
        class_size=40,
        support_pct=30,
        standard_pct=50,
        extension_pct=20,
        equipment="Bảng và máy chiếu",
    ),
    sample=True,
)


def session_id(request: Request, response: Response) -> str:
    session = request.cookies.get("soan_toan_session", "")
    if re.fullmatch(r"[0-9a-f]{32}", session):
        return session
    session = uuid4().hex
    response.set_cookie("soan_toan_session", session, httponly=True, samesite="lax")
    return session


def get_plan(session: str, plan_id: str) -> LessonPlan:
    if plan_id == "sample":
        return sample
    plan = history.get(session, plan_id) if session else None
    if plan is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy phiên bản giáo án.")
    return plan


@app.get("/", include_in_schema=False)
def index():
    entry = FRONTEND_DIST / "index.html"
    if not entry.is_file():
        return PlainTextResponse(
            "Chưa có bản build React. Chạy npm --prefix frontend run build từ thư mục gốc.",
            status_code=503,
        )
    return FileResponse(entry, headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------------------
# Syllabus & Direct SGK Source Viewer Endpoints (Week 2 TV4)
# ---------------------------------------------------------------------------


@app.get("/api/syllabus")
def list_syllabus():
    """Return all 16 core lessons + 6 chapter review sections from syllabus_index.json."""
    syllabus_map = _load_syllabus_map()
    return [entry.model_dump(mode="json") for entry in syllabus_map.values()]


@app.get("/api/chunks/{chunk_id}")
def read_chunk(chunk_id: str):
    """Direct textbook source viewer by ``chunk_id``."""
    chunk = _load_chunk_map().get(chunk_id)
    if chunk is None:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy đoạn nguồn SGK '{chunk_id}'.")
    return chunk.model_dump(mode="json")


# ---------------------------------------------------------------------------
# Diagnostic Pre-check & 0-PII Class Calibration Endpoints (Bloom Loop)
# ---------------------------------------------------------------------------


@app.post("/api/lessons/{lesson_id}/diagnostic", response_model=DiagnosticQuiz)
def create_diagnostic_quiz(lesson_id: str, request: Request):
    """Generate a scoped 5-minute Bloom-tagged pre-check quiz for a lesson."""
    client = getattr(request.app.state, "llm_client", None)
    try:
        return generate_diagnostic_quiz(lesson_id, llm=client)
    except KeyError:
        raise HTTPException(
            status_code=404, detail=f"Không tìm thấy bài học '{lesson_id}'."
        ) from None


@app.post("/api/diagnostic/calibrate", response_model=DiagnosticCalibrationResult)
def calibrate_diagnostic(payload: DiagnosticCalibrationRequest):
    """Compute tier ratios (sum == 100%) and suggested learning gaps from class-level counts only."""
    _reject_personal_data(*payload.missed_misconceptions, *payload.missed_question_labels)
    return calibrate_classroom_profile(payload)


# ---------------------------------------------------------------------------
# Lesson Plan CRUD, Patching, Versioning, Rollback & Chat-Edit Endpoints
# ---------------------------------------------------------------------------


@app.get("/api/plans", response_model=list[LessonPlan])
def list_plans(request: Request, response: Response):
    return history.list(session_id(request, response))


def _safe_dataset_hash() -> str:
    try:
        return get_default_retriever().dataset_hash
    except Exception:
        return ""


def _persist_graph_result(
    sid: str,
    result: GraphState,
    *,
    parent_plan: LessonPlan | None = None,
) -> tuple[LessonPlan, VersionSnapshot]:
    """Persist GraphState history/rollback and RunMetadata into SQLite storage."""
    if result.status == "FAILED" and result.plan is None:
        detail = "; ".join(
            f"{issue.code}: {issue.evidence}" for issue in result.hard_issues if issue.evidence
        ) or "Không thể tạo giáo án từ hệ thống Multi-Agent."
        raise HTTPException(status_code=502, detail=detail)

    existing_plans = history.list(sid)
    base_version = max((p.version for p in existing_plans), default=0)

    winning_snapshot: VersionSnapshot | None = None
    last_saved: VersionSnapshot | None = None
    winning_id = result.plan.id if result.plan is not None else None

    if result.history:
        for idx, snap in enumerate(result.history):
            seq_version = base_version + idx + 1
            snap_plan = snap.plan
            updates: dict[str, Any] = {"version": seq_version}
            if idx == 0 and parent_plan is not None:
                updates["parent_id"] = parent_plan.id
            if result.plan is not None and snap_plan.id == winning_id:
                updates["review_status"] = result.plan.review_status
                updates["warnings"] = list(result.plan.warnings)
            updated_plan = snap_plan.model_copy(update=updates)
            saved_snap = history.save_version(
                sid,
                snap.model_copy(update={"version": seq_version, "plan": updated_plan}),
            )
            last_saved = saved_snap
            if updated_plan.id == winning_id:
                winning_snapshot = saved_snap

        if winning_snapshot is None:
            winning_snapshot = last_saved
        assert winning_snapshot is not None and last_saved is not None

        if winning_snapshot.plan.id != last_saved.plan.id:
            rb_version = base_version + len(result.history) + 1
            rb_plan = winning_snapshot.plan.model_copy(
                update={
                    "id": uuid4().hex,
                    "parent_id": last_saved.plan.id,
                    "version": rb_version,
                }
            )
            winning_snapshot = history.save_version(
                sid,
                VersionSnapshot(
                    version=rb_version,
                    plan=rb_plan,
                    hard_issues=list(winning_snapshot.hard_issues),
                    math_results=list(winning_snapshot.math_results),
                    review=winning_snapshot.review,
                    patched_activity_ids=list(winning_snapshot.patched_activity_ids),
                    diff_summary=[
                        "Khôi phục phiên bản tối ưu nhất sau kiểm định (rollback tự động)."
                    ],
                ),
            )
    else:
        assert result.plan is not None
        seq_version = base_version + 1
        updates = {"version": seq_version}
        if parent_plan is not None:
            updates["parent_id"] = parent_plan.id
        saved_plan = result.plan.model_copy(update=updates)
        winning_snapshot = history.save_version(
            sid,
            VersionSnapshot(
                version=seq_version,
                plan=saved_plan,
                hard_issues=list(result.hard_issues),
                math_results=list(result.math_results),
                review=result.review,
                patched_activity_ids=[],
                diff_summary=[],
            ),
        )

    if result.metadata is not None:
        history.save_run_log(sid, result.metadata, plan_id=winning_snapshot.plan.id)

    return winning_snapshot.plan, winning_snapshot


def _generate_plan_via_graph(
    sid: str,
    profile: ClassroomProfile,
    *,
    lesson_id: str | None = None,
    custom_objectives: list[str] | None = None,
    natural_request: str | None = None,
    parent_plan: LessonPlan | None = None,
) -> tuple[LessonPlan, VersionSnapshot]:
    """Run the real Multi-Agent LangGraph workflow and persist all reviewed snapshots."""
    target_lesson_id = (lesson_id or "B16").strip()
    state = GraphState(
        request=RoutingRequest(
            mode="create",
            text=(natural_request or "").strip(),
            lesson_id=target_lesson_id,
            objectives=custom_objectives,
            profile=profile,
        ),
        profile=profile,
        metadata=RunMetadata(run_id=uuid4().hex, dataset_hash=_safe_dataset_hash()),
    )
    result = run_graph(state)
    return _persist_graph_result(sid, result, parent_plan=parent_plan)


def _build_local_edit_spec(plan: LessonPlan, context: Any) -> CurriculumSpec:
    syllabus_map = _load_syllabus_map()
    lesson_id = plan.lesson_id or context.lesson_id
    entry = syllabus_map.get(lesson_id)
    by_text = {obj.text: obj for obj in entry.objectives} if entry else {}
    confirmed = []
    for idx, text in enumerate(plan.objectives, start=1):
        matched = by_text.get(text)
        if matched is not None:
            confirmed.append(matched.model_copy(update={"status": "confirmed"}))
        else:
            confirmed.append(
                SyllabusObjective(id=f"{lesson_id}_OBJ_{idx}", text=text, status="confirmed")
            )
    return CurriculumSpec(
        lesson_id=lesson_id,
        title=plan.title,
        duration_min=plan.profile.duration_min,
        buffer_min=plan.buffer_min,
        confirmed_objectives=confirmed,
        allowed_chunk_ids=sorted(context.all_chunk_ids()),
        forbidden_concepts=list(entry.forbidden_future_concepts) if entry else [],
    )


REPLAN_NOTICE = (
    "AI sẽ soạn lại cả giáo án theo yêu cầu này, thường mất 2–4 phút. Bản hiện tại vẫn còn trong Lịch sử giáo án."
)


def _activity_name(plan: LessonPlan, target: Activity) -> str:
    """Name an activity the way the lesson plan numbers it."""
    number = next(idx for idx, activity in enumerate(plan.activities, start=1) if activity.id == target.id)
    return f"Hoạt động {number}"


_TIME_REQUEST_RE = re.compile(r"phút|thời\s+(?:lượng|gian)|rút\s+ngắn|kéo\s+dài", re.IGNORECASE)


_LEVEL_REQUEST_RE = re.compile(r"\b(?:muc|nhom|phieu)\s+([abc])\b")
_LEVEL_TIERS = {"a": "support", "b": "standard", "c": "extension"}
_PRODUCT_REQUEST_RE = re.compile(r"\bsan pham\b")
_TEACHER_REQUEST_RE = re.compile(r"\b(?:huong dan|phan|viec cua|hoat dong cua)(?: cho)? giao vien\b")
_NEW_CONTENT_RE = re.compile(r"\b(?:vi du|bai toan|bai tap|cau hoi|tinh huong)\b")
_CORRECTION_REQUEST_RE = re.compile(r"\b(?:cho dung|giai lai|dap an|loi giai|sua loi|theo ghi chu)\b")


def _editable_activity_fields(instruction: str, target: Activity) -> list[str]:
    """Fields one AI edit may change: only the named part, or the whole activity when no part is named.

    Minutes stay fixed unless asked for, so the lesson keeps its length.
    """
    text = _normalize_ascii(instruction)
    levels = {_LEVEL_TIERS[letter] for letter in _LEVEL_REQUEST_RE.findall(text)}
    named_tiers = [index for index, tier in enumerate(target.tiers) if tier.tier in levels]
    fields: list[str] = []
    if not _NEW_CONTENT_RE.search(text):
        if _PRODUCT_REQUEST_RE.search(text):
            products = named_tiers or range(len(target.tiers))
            fields += [f"tiers[{index}].expected_product" for index in products]
            if not named_tiers:
                fields.append("expected_product")
        if _TEACHER_REQUEST_RE.search(text):
            fields.append("teacher_action")
    if not fields:
        fields = [f"tiers[{index}]" for index in named_tiers] or [
            "description", "teacher_action", "student_action", "expected_product",
            # Worksheets belong to the practice activity; an edit does not add them elsewhere.
            *(["tiers"] if target.tiers else []),
        ]
    if _TIME_REQUEST_RE.search(normalize("NFC", instruction)):
        fields.append("minutes")
    return fields


def _keep_answer_checks(before: Activity, candidate: LessonPlan) -> LessonPlan:
    """A question and answer the edit left alone keep their automatic check, even if the model dropped it."""
    checks = {(tier.tier, tier.task, tier.answer): tier.verification for tier in before.tiers}

    def restore(activity: Activity) -> Activity:
        if activity.id != before.id:
            return activity
        tiers = [
            tier if tier.verification
            else tier.model_copy(update={"verification": checks.get((tier.tier, tier.task, tier.answer))})
            for tier in activity.tiers
        ]
        return activity.model_copy(update={"tiers": tiers})

    return candidate.model_copy(update={"activities": [restore(activity) for activity in candidate.activities]})


_LOCAL_EDIT_ONLY = (
    "Giáo viên chỉ muốn sửa phần này, không soạn lại giáo án. Nếu nội dung đã đúng, hãy viết lại phần bị nhận xét "
    "cho rõ ràng và đầy đủ hơn."
)


def _is_same_part(before: Activity | None, now: Activity, path: str) -> bool:
    """Whether the part a finding points at is still the text the reviewer read."""
    if before is None:
        return False
    tier = re.match(r"tiers\[(\d+)\]", path)
    if tier:
        index = int(tier[1])
        return before.tiers[index:index + 1] == now.tiers[index:index + 1]
    return before.model_copy(update={"tiers": []}) == now.model_copy(update={"tiers": []})


def _latest_checks(sid: str, plan: LessonPlan) -> tuple[list[Issue], VersionSnapshot | None]:
    """The automatic findings on this version, and the latest version the reviewer has read."""
    snapshots = history.list_snapshots(sid, plan_id=plan.id, ascending=False)
    position = next((idx for idx, item in enumerate(snapshots) if item.plan.id == plan.id), None)
    if position is None:
        return [], None
    # A manual edit has no review of its own; an older one still describes the parts nobody touched since.
    return snapshots[position].hard_issues, next((item for item in snapshots[position:] if item.review), None)


def _known_findings(sid: str, plan: LessonPlan, target: Activity, fields: list[str]) -> list[Issue]:
    """Findings already reported on the parts about to be rewritten, so the model knows what is wrong there."""
    hard_issues, reviewed = _latest_checks(sid, plan)
    index = plan.activities.index(target)

    def path_in_target(issue: Issue) -> str | None:
        path = issue.field_path or ""
        place = re.match(r"activities\[(\d+)\](?:\.|$)", path)
        if place and int(place[1]) == index:
            return path[place.end():]
        return path if issue.activity_id == target.id and not place else None

    issues = [(issue, path_in_target(issue)) for issue in hard_issues]
    if reviewed is not None:
        before = next((activity for activity in reviewed.plan.activities if activity.id == target.id), None)
        for issue in reviewed.review.issues:
            path = path_in_target(issue)
            if path is not None and _is_same_part(before, target, path):
                issues.append((issue, path))

    findings = []
    for issue, path in issues:
        if path is None or issue.severity == "minor":
            continue
        if not path.startswith(tuple(fields)):
            if "description" not in fields:
                continue  # the teacher named one part, and this finding is about another one
            path = "minutes" if path == "minutes" else "description"
        findings.append(issue.model_copy(update={"activity_id": target.id, "field_path": path}))
    return findings


def _exit_findings(sid: str, plan: LessonPlan, ids: set[str]) -> list[Issue]:
    """Findings already reported on these end-of-lesson questions, as long as their text is still the same."""
    hard_issues, reviewed = _latest_checks(sid, plan)
    issues = [(issue, plan) for issue in hard_issues]
    if reviewed is not None:
        issues += [(issue, reviewed.plan) for issue in reviewed.review.issues]
    findings = []
    for issue, read in issues:
        place = re.match(r"exit_ticket\[(\d+)\]", issue.field_path or "")
        if place is None or issue.severity == "minor":
            continue
        now = plan.exit_ticket[int(place[1]):int(place[1]) + 1]
        if now and now[0].id in ids and read.exit_ticket[int(place[1]):int(place[1]) + 1] == now:
            findings.append(issue)
    return findings


def _teacher_directive(evidence: str, suggestion: str, field_path: str, activity_id: str | None = None) -> Issue:
    return Issue(
        severity="major", source="critic", code="TEACHER_EDIT", activity_id=activity_id,
        field_path=field_path, evidence=evidence, suggestion=suggestion,
    )


def _patched_by_ai(plan: LessonPlan, issues: list[Issue], client: Any) -> LessonPlan:
    """Let the Designer rewrite only the places these issues name. Raises ValueError when nothing came of it."""
    def request_patch(asked: list[Issue]) -> PlanPatch:
        review = ReviewResult(passed=False, blocking_count=1, quality_score=70.0, issues=asked)
        return designer.patch_lesson_plan(plan, review, [], llm=client)

    patch = request_patch(issues)
    if patch.requires_replan:
        # The teacher picked these parts, so a new lesson plan is never the answer to a refusal.
        logger.info("AI refused a local edit (%s); asking once more", patch.reason)
        patch = request_patch([
            issue.model_copy(update={"suggestion": f"{issue.suggestion}. {_LOCAL_EDIT_ONLY}"})
            if issue.code == "TEACHER_EDIT" else issue
            for issue in issues
        ])
    if patch.requires_replan:
        raise ValueError(f"AI refused the edit: {patch.reason}")

    candidate = merge_allowed_fields(plan, patch)
    if candidate is plan:
        raise ValueError("Patch produced no changes.")
    for activity in plan.activities:
        candidate = _keep_answer_checks(activity, candidate)
    return candidate


def _token_usage(client: Any) -> TokenUsage:
    usage = getattr(client, "token_usage", None)
    return usage if isinstance(usage, TokenUsage) else TokenUsage()


def _apply_ai_local_edit(
    sid: str,
    plan: LessonPlan,
    target: Activity,
    instruction: str,
    *,
    client: Any,
) -> tuple[LessonPlan, VersionSnapshot]:
    """Use Designer surgical patch + Validators/SymPy + Critic on a single local activity edit."""
    started, usage_before = perf_counter(), _token_usage(client)
    fields = _editable_activity_fields(instruction, target)
    findings = (
        _known_findings(sid, plan, target, fields)
        if _CORRECTION_REQUEST_RE.search(_normalize_ascii(instruction)) else []
    )
    evidence = f"Yêu cầu chỉnh sửa cục bộ của giáo viên: {instruction}"
    directives = [_teacher_directive(evidence, instruction, field, target.id) for field in fields]
    candidate = _patched_by_ai(plan, [*directives, *findings], client)
    return _review_and_save(
        sid, plan, candidate, [f"AI sửa {_activity_name(plan, target)}: {instruction}"],
        client=client, started=started, usage_before=usage_before,
    )


_EXIT_NUMBER_RE = re.compile(r"\b(?:cau(?: hoi)?(?: kiem tra)?(?: cuoi gio)?|et)\s*(\d+)\b")


def _apply_ai_exit_edit(
    sid: str, plan: LessonPlan, instruction: str, *, client: Any,
) -> tuple[LessonPlan, VersionSnapshot]:
    """Rewrite the end-of-lesson questions: the numbered ones, or all of them when no number is given."""
    started, usage_before = perf_counter(), _token_usage(client)
    text = _normalize_ascii(instruction)
    numbers = {int(number) for number in _EXIT_NUMBER_RE.findall(text)}
    ids = [item.id for index, item in enumerate(plan.exit_ticket, start=1) if index in numbers]
    ids = ids or [item.id for item in plan.exit_ticket]
    findings = _exit_findings(sid, plan, set(ids)) if _CORRECTION_REQUEST_RE.search(text) else []
    evidence = f"Yêu cầu của giáo viên về câu kiểm tra cuối giờ: {instruction}"
    candidate = _patched_by_ai(plan, [
        *(_teacher_directive(evidence, instruction, f"exit_ticket[{item_id}]") for item_id in ids), *findings,
    ], client)
    return _review_and_save(
        sid, plan, candidate, [f"AI sửa câu kiểm tra cuối giờ: {instruction}"],
        client=client, started=started, usage_before=usage_before, only_questions=set(ids),
    )


# Checks on the whole plan that the Designer can repair by itself.
_SECTION_CODES = {
    "docx-sec-activities": {"TIME_BUDGET_EXCEEDED"},
    "docx-sec-worksheets": {"MISSING_REQUIRED_TIER", "MISSING_DIFFERENTIATED_ACTIVITY"},
}
# The reviewer ends with this advice for a plan that was repaired before. A first correction keeps the question.
_REPLACE_QUESTION_ADVICE = " Giáo án đã qua một lượt sửa"
_CORRECT_FLAGGED = (
    "Tự giải lại trước khi sửa. Chỉ sửa đúng chỗ bị nhận xét, giữ nguyên đề và các phương án nếu chúng không sai; "
    "nếu kết quả trùng một phương án thì chỉ sửa answer"
)
_REPLACE_FLAGGED = (
    "Lần sửa trước chưa đúng. Hãy thay bằng câu khác cùng mục tiêu, số liệu đơn giản, chắc chắn giải đúng, "
    "viết lại đồng bộ đề, phương án và đáp án"
)


def _flagged_issues(sid: str, plan: LessonPlan, places: Sequence[FlaggedPlace]) -> dict[str, list[Issue]]:
    """Turn the flagged places into repair issues, grouped by the part of the plan they belong to."""
    hard_issues, _ = _latest_checks(sid, plan)
    groups: dict[str, list[Issue]] = {}

    def add(group: str, note: str, paths: list[str], findings: list[Issue], activity_id: str | None = None) -> None:
        evidence = f"Phần kiểm tra báo: {note or 'chỗ này cần xem lại.'}"
        suggestion = _REPLACE_FLAGGED if flagged.second_try else _CORRECT_FLAGGED
        if not flagged.second_try:
            findings = [
                issue.model_copy(update={"suggestion": issue.suggestion.split(_REPLACE_QUESTION_ADVICE)[0]})
                for issue in findings
            ]
        groups.setdefault(group, []).extend([
            *(_teacher_directive(evidence, suggestion, path, activity_id) for path in paths), *findings,
        ])

    for flagged in places:
        if flagged.recheck_only:
            continue
        # The note quotes the plan; it is only dropped if it looks like personal data.
        note = "" if personal_data_message(flagged.note) else flagged.note.strip()
        kind, _, name = flagged.place.partition("-")
        if flagged.place == "exit-section":
            add("exit", note, ["exit_ticket"], [])
        elif kind == "exit" and any(item.id == name for item in plan.exit_ticket):
            add("exit", note, [f"exit_ticket[{name}]"], _exit_findings(sid, plan, {name}))
        elif flagged.place == "pivot-section":
            add("pivot", note, ["pivot_rules"], [])
        elif flagged.place == "answer-main":
            add("answer", note, ["answer"], [])
        elif flagged.place in _SECTION_CODES:
            codes = _SECTION_CODES[flagged.place]
            add("section", note, [], [issue for issue in hard_issues if issue.code in codes])
        elif kind == "tier":
            for activity in plan.activities:
                fields = [f"tiers[{index}]" for index, tier in enumerate(activity.tiers) if tier.tier == name]
                if fields:
                    add(activity.id, note, fields, _known_findings(sid, plan, activity, fields), activity.id)
        elif kind == "activity":
            for activity in plan.activities:
                if activity.id == name:
                    fields = ["description", "teacher_action", "student_action", "expected_product"]
                    fields += ["shared_core"] if activity.shared_core else []
                    add(name, note, fields, _known_findings(sid, plan, activity, fields), name)
    return {group: issues for group, issues in groups.items() if issues}


def _fix_flagged_places(
    sid: str, plan: LessonPlan, payload: FixFlaggedRequest, *, client: Any,
) -> tuple[LessonPlan, VersionSnapshot]:
    """Correct every flagged place in one version, so one undo brings the previous plan back."""
    started, usage_before = perf_counter(), _token_usage(client)
    groups = _flagged_issues(sid, plan, payload.places)
    candidate = plan
    if groups:
        try:
            candidate = _patched_by_ai(plan, [issue for issues in groups.values() for issue in issues], client)
        except (LLMError, ValueError) as error:
            # A busy provider will not answer smaller requests either.
            if len(groups) == 1 or getattr(error, "status_code", None) in {401, 403, 429}:
                raise
            logger.info("Fixing everything at once failed (%s); fixing part by part", error)
            for issues in groups.values():
                try:
                    candidate = _patched_by_ai(candidate, issues, client)
                except (LLMError, ValueError) as part_error:
                    logger.info("One flagged part was not fixed: %s", part_error)
            if candidate is plan:
                raise
    elif not any(flagged.recheck_only for flagged in payload.places):
        raise ValueError("None of these places can be corrected by the AI.")
    if candidate is plan:
        candidate = plan.model_copy(update={"id": uuid4().hex, "parent_id": plan.id}, deep=True)
        summary = "AI kiểm tra lại các câu vừa sửa."
    else:
        summary = f"AI sửa {len(payload.places)} chỗ được báo trong Kết quả kiểm tra."
    return _review_and_save(
        sid, plan, candidate, [summary], client=client, started=started, usage_before=usage_before,
        only_questions=_questions_at(plan, payload.places),
    )


def _questions_at(plan: LessonPlan, places: Sequence[FlaggedPlace]) -> set[str] | None:
    """The IDs of the questions to solve again, or None when these places need a review of the whole plan."""
    ids = set()
    for flagged in places:
        kind, _, name = flagged.place.partition("-")
        if kind == "tier" and flagged.recheck_only:
            ids.update(f"{activity.id}.{name}" for activity in plan.activities if any(t.tier == name for t in activity.tiers))
        elif kind == "exit" and any(item.id == name for item in plan.exit_ticket):
            ids.add(name)
        else:
            return None
    return ids


def _still_applies(issue: Issue, before: LessonPlan, now: LessonPlan, checked_again: set[str]) -> bool:
    """Whether a finding of an earlier review is about text that is still the same."""
    path = issue.field_path or ""
    place = re.match(r"(activities|exit_ticket)\[(\d+)\]\.?(.*)", path)
    if place and place[1] == "exit_ticket":
        index = slice(int(place[2]), int(place[2]) + 1)
        current = now.exit_ticket[index]
        return before.exit_ticket[index] == current and all(item.id not in checked_again for item in current)
    index = int(place[2]) if place else next(
        (idx for idx, activity in enumerate(now.activities) if activity.id == issue.activity_id), None,
    )
    if index is not None:
        if index >= min(len(before.activities), len(now.activities)):
            return False
        tier = re.match(r"tiers\[(\d+)\]", place[3] if place else path)
        activity = now.activities[index]
        if tier and any(f"{activity.id}.{item.tier}" in checked_again for item in activity.tiers[int(tier[1]):int(tier[1]) + 1]):
            return False
        return _is_same_part(before.activities[index], activity, place[3] if place else path)
    field = re.split(r"[.\[]", path)[0]
    return field not in LessonPlan.model_fields or getattr(before, field) == getattr(now, field)


def _check_questions_again(
    plan: LessonPlan, reviewed: VersionSnapshot, ids: set[str], client: Any,
) -> ReviewResult:
    """Solve only these questions again and keep what the last review said about everything that did not change.

    A full review costs four requests, and may call an answer nobody touched wrong the second time.
    """
    asked = plan.model_copy(update={
        "activities": [
            activity.model_copy(update={"tiers": [t for t in activity.tiers if f"{activity.id}.{t.tier}" in ids]})
            for activity in plan.activities
        ],
        "exit_ticket": [item for item in plan.exit_ticket if item.id in ids],
    })
    solutions = critic.solve_questions(asked, llm=client)
    verdicts = critic.compare_answers(asked, solutions, llm=client)
    fresh = settle_answers(plan, ReviewResult(passed=True, answer_checks=verdicts), solutions)
    before = {question.id: question for question in plan_questions(reviewed.plan)}
    unchanged = {question.id for question in plan_questions(plan) if before.get(question.id) == question} - ids
    issues = [
        *(issue for issue in reviewed.review.issues if _still_applies(issue, reviewed.plan, plan, ids)), *fresh.issues,
    ]
    blocking = sum(issue.severity == "critical" for issue in issues)
    return reviewed.review.model_copy(update={
        "answer_checks": [
            *(verdict for verdict in reviewed.review.answer_checks if verdict.id in unchanged), *fresh.answer_checks,
        ],
        "issues": issues, "blocking_count": blocking, "passed": blocking == 0,
    })


def _review_and_save(
    sid: str,
    plan: LessonPlan,
    candidate: LessonPlan,
    diff_summary: list[str],
    *,
    client: Any,
    started: float,
    usage_before: TokenUsage,
    only_questions: set[str] | None = None,
) -> tuple[LessonPlan, VersionSnapshot]:
    """Check an AI edit the way a new plan is checked, then save it as the next version.

    When only questions changed, solving those again is enough. A finished edit is kept even if the provider
    refuses the check; the page then shows its answers as not checked yet.
    """
    # Warnings describe the version before this edit; the reviewer would report them again.
    candidate = candidate.model_copy(update={"warnings": []})

    hard_issues: list[Issue] = []
    math_results: list[Any] = []
    review: ReviewResult | None = None

    syllabus_map = _load_syllabus_map()
    if plan.lesson_id and plan.lesson_id in syllabus_map:
        reviewed = _latest_checks(sid, plan)[1] if only_questions else None
        # Solving questions again needs no textbook excerpts, only the list of sources a plan may name.
        context = (
            full_scope_context(plan.lesson_id, plan.profile, syllabus=syllabus_map, chunks=list(_load_chunk_map().values()))
            if reviewed else retrieve_context(plan.lesson_id, plan.profile)
        )
        spec = _build_local_edit_spec(candidate, context)
        hard_issues, math_results = validators.run_validators_with_math(candidate, spec, context)
        try:
            review = (
                _check_questions_again(candidate, reviewed, only_questions, client) if reviewed
                else critic.review_lesson_plan(candidate, spec, context, hard_issues, llm=client)
            )
        except (LLMError, ValueError) as error:
            if candidate.activities == plan.activities and candidate.exit_ticket == plan.exit_ticket:
                raise
            logger.warning("The AI edit is saved without a new check: %s", error)
        review_status = decide_review_status(candidate, hard_issues, review, math_results)
    else:
        # Without a known lesson there is no scope to check and no Critic review.
        hard_issues, math_results = validators.run_validators_with_math(candidate, None, None)
        review_status = "NEEDS_REVIEW"

    # The findings below describe the edited plan, so findings of the previous version are dropped.
    warnings = [
        *finding_warnings(hard_issues, review.issues if review else []),
        *unchecked_answers_warning(candidate, review),
    ]
    if review_status == "NEEDS_REVIEW":
        warnings.insert(0, "Sau khi sửa vẫn còn chỗ cần giáo viên rà soát.")

    existing_plans = history.list(sid)
    next_version = max((p.version for p in existing_plans), default=0) + 1
    final_plan = candidate.model_copy(
        update={
            "version": next_version,
            "review_status": review_status,
            "warnings": warnings,
        }
    )
    saved_snapshot = history.save_version(
        sid,
        VersionSnapshot(
            version=next_version,
            plan=final_plan,
            hard_issues=hard_issues,
            math_results=math_results,
            review=review,
            patched_activity_ids=[
                now.id for before, now in zip(plan.activities, candidate.activities) if before != now
            ],
            diff_summary=diff_summary,
        ),
    )

    usage_after = _token_usage(client)
    delta_usage = TokenUsage(
        prompt_tokens=max(0, usage_after.prompt_tokens - usage_before.prompt_tokens),
        completion_tokens=max(0, usage_after.completion_tokens - usage_before.completion_tokens),
        total_tokens=max(0, usage_after.total_tokens - usage_before.total_tokens),
    )
    settings = getattr(client, "settings", None)
    history.save_run_log(
        sid,
        RunMetadata(
            run_id=uuid4().hex,
            model=getattr(settings, "model", "") or "",
            dataset_hash=_safe_dataset_hash(),
            latency_ms=round((perf_counter() - started) * 1000),
            token_usage=delta_usage,
        ),
        plan_id=saved_snapshot.plan.id,
    )
    return saved_snapshot.plan, saved_snapshot


@app.get("/api/sessions/snapshots", response_model=list[VersionSnapshot])
def list_session_snapshots(request: Request, response: Response):
    """List all stored VersionSnapshots (with diffs, review & issues) in current session."""
    return history.list_snapshots(session_id(request, response), ascending=False)


@app.get("/api/sessions/run-logs", response_model=list[RunMetadata])
def list_session_run_logs(
    request: Request,
    response: Response,
    plan_id: str | None = Query(default=None),
):
    """List persisted Multi-Agent execution logs (model, latency, token usage) in current session."""
    return history.list_run_logs(session_id(request, response), plan_id=plan_id)


@app.post("/api/plans", response_model=LessonPlan, status_code=201)
def create_plan(payload: CreatePlanRequest, request: Request, response: Response):
    sid = session_id(request, response)
    _reject_personal_data(*_profile_texts(payload), payload.natural_request, *(payload.objectives or []))
    profile = ClassroomProfile.model_validate(
        payload.model_dump(exclude={"lesson_id", "objectives", "natural_request"})
    )
    if getattr(request.app.state, "llm_client", None) is not None:
        saved_plan, _ = _generate_plan_via_graph(
            sid,
            profile,
            lesson_id=payload.lesson_id,
            custom_objectives=payload.objectives,
            natural_request=payload.natural_request,
        )
        return saved_plan

    if payload.lesson_id is None and payload.objectives is None and not payload.natural_request:
        plan = build_demo_plan(profile)
    else:
        plan = _build_grounded_plan(
            profile,
            lesson_id=payload.lesson_id,
            custom_objectives=payload.objectives,
            natural_request=payload.natural_request,
        )
    return history.save(sid, plan)


@app.get("/api/plans/{plan_id}", response_model=LessonPlan)
def read_plan(plan_id: str, request: Request, response: Response):
    return get_plan(session_id(request, response), plan_id)


@app.get("/api/plans/{plan_id}/bloom")
def plan_bloom(plan_id: str, request: Request, response: Response):
    """Serve the same objective matrix and rubric as the exported files, so the UI never recomputes them."""
    plan = get_plan(session_id(request, response), plan_id)
    return {
        "objectives": [{"level": level, "items": items} for level, items in group_objectives_by_level(plan)],
        "matrix": build_bloom_matrix(plan),
        "rubric": build_bloom_rubric(plan),
        "note": BLOOM_MOET_NOTE,
    }


@app.get("/api/plans/{plan_id}/student", response_model=LessonPlan)
def plan_student_edition(plan_id: str, request: Request, response: Response):
    """Serve the plan as the student files print it, so the page shows the same hints and hides the same answers."""
    return student_edition(get_plan(session_id(request, response), plan_id))


@app.get("/api/plans/{plan_id}/versions", response_model=list[VersionSnapshot])
def list_plan_versions(plan_id: str, request: Request, response: Response):
    sid = session_id(request, response)
    if plan_id == "sample":
        return [VersionSnapshot(version=sample.version, plan=sample)]
    snapshots = history.list_snapshots(sid, plan_id=plan_id, ascending=False)
    if not snapshots:
        raise HTTPException(status_code=404, detail="Không tìm thấy lịch sử phiên bản giáo án.")
    return snapshots


@app.patch("/api/plans/{plan_id}", response_model=LessonPlan)
def patch_plan(
    plan_id: str,
    patch: PlanManualEdit,
    request: Request,
    response: Response,
):
    """Apply plan-level inline edits from the DOCX preview editor as a new DRAFT version."""
    session = session_id(request, response)
    plan = get_plan(session, plan_id)
    provided = patch.model_fields_set
    if not provided:
        raise HTTPException(status_code=422, detail="Chưa có nội dung nào để cập nhật.")

    pii_texts: list[str | None] = []
    updates: dict[str, Any] = {}
    if "title" in provided and patch.title is not None:
        clean_title = patch.title.strip()
        if not clean_title:
            raise HTTPException(status_code=422, detail="Tiêu đề bài học không được để trống.")
        pii_texts.append(clean_title)
        updates["title"] = clean_title
    if "objectives" in provided and patch.objectives is not None:
        clean_objectives = [item.strip() for item in patch.objectives if item and item.strip()]
        if not clean_objectives:
            raise HTTPException(status_code=422, detail="Cần ít nhất một mục tiêu bài học.")
        pii_texts.extend(clean_objectives)
        updates["objectives"] = clean_objectives
    if "shared_core_task" in provided and patch.shared_core_task is not None:
        clean_core = patch.shared_core_task.strip()
        pii_texts.append(clean_core)
        updates["shared_core_task"] = clean_core
    if "answer" in provided and patch.answer is not None:
        clean_answer = patch.answer.strip()
        pii_texts.append(clean_answer)
        updates["answer"] = clean_answer
    if "pivot_rules" in provided and patch.pivot_rules is not None:
        clean_pivots = [item.strip() for item in patch.pivot_rules if item and item.strip()]
        pii_texts.extend(clean_pivots)
        updates["pivot_rules"] = clean_pivots
    if "exit_ticket" in provided and patch.exit_ticket is not None:
        for item in patch.exit_ticket:
            pii_texts.extend([item.question, *item.options, item.answer])
        updates["exit_ticket"] = patch.exit_ticket

    if not updates:
        raise HTTPException(status_code=422, detail="Chưa có nội dung hợp lệ để cập nhật.")
    _reject_personal_data(*pii_texts)

    updated = plan.model_copy(
        update={
            "id": uuid4().hex,
            "parent_id": plan.id,
            "review_status": "DRAFT",
            **updates,
        }
    )
    return _snapshot_after_manual_edit(
        session,
        updated,
        None,
        diff_summary=["Chỉnh sửa trực tiếp trên bản xem trước giáo án."],
    ).plan


@app.patch("/api/plans/{plan_id}/activities/{activity_id}", response_model=LessonPlan)
def patch_activity(
    plan_id: str,
    activity_id: str,
    patch: ActivityEdit,
    request: Request,
    response: Response,
):
    session = session_id(request, response)
    plan = get_plan(session, plan_id)
    _reject_personal_data(
        patch.title, patch.description, patch.teacher_action, patch.student_action, patch.expected_product, patch.shared_core,
        *(text for tier in patch.tiers or [] for text in (tier.task, *tier.hints, tier.expected_product, tier.answer)),
    )
    try:
        updated = _apply_activity_patch(plan, activity_id, patch)
    except KeyError:
        raise HTTPException(status_code=404, detail="Không tìm thấy hoạt động.") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return _snapshot_after_manual_edit(session, updated, activity_id).plan


@app.post("/api/plans/{plan_id}/rollback", response_model=VersionSnapshot)
def rollback_plan(plan_id: str, request: Request, response: Response):
    """Restore an earlier version into a brand-new immutable version snapshot."""
    sid = session_id(request, response)
    try:
        return history.rollback(sid, plan_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Không tìm thấy phiên bản để khôi phục.") from None


def _ai_failed_message(error: Exception) -> str:
    if not isinstance(error, LLMError):
        return _EDIT_REFUSED_MESSAGE
    if error.reason in {"rate_limit_wait_too_long", "insufficient_quota"}:
        return "Khóa AI đang dùng đã hết lượt gọi miễn phí lúc này. Giáo án vẫn giữ nguyên, bạn thử lại sau."
    return "AI đang bận nên chưa sửa được. Giáo án vẫn giữ nguyên, bạn thử lại sau khoảng 1 phút."


def _edited_message(text: str, snapshot: VersionSnapshot) -> str:
    return text if snapshot.review else f"{text} {_NOT_CHECKED_MESSAGE}"


_NOT_CHECKED_MESSAGE = "AI chưa kiểm tra lại được vì hết lượt gọi, bạn đọc lại phần này giúp."
_EDIT_REFUSED_MESSAGE = (
    "AI chưa sửa được theo yêu cầu này. Giáo án vẫn giữ nguyên. Bạn viết rõ muốn đổi câu nào, "
    "đổi thành gì, hoặc bấm “Sửa” để tự sửa."
)
_NO_AI_MESSAGE = "Chưa cài AI nên chưa sửa được. Giáo án vẫn giữ nguyên, bạn bấm “Sửa” để tự sửa."


@app.post("/api/plans/{plan_id}/fix-flagged", response_model=FixFlaggedResponse)
def fix_flagged_places(plan_id: str, payload: FixFlaggedRequest, request: Request, response: Response):
    """Let the AI correct the places of the check list, then check the whole plan again."""
    sid = session_id(request, response)
    plan = get_plan(sid, plan_id)
    client = getattr(request.app.state, "llm_client", None)
    if client is None:
        return FixFlaggedResponse(message=_NO_AI_MESSAGE)
    try:
        updated_plan, snapshot = _fix_flagged_places(sid, plan, payload, client=client)
    except (LLMError, ValueError, KeyError, RuntimeError) as exc:
        logger.warning("AI could not fix the flagged places, the plan stays as it was: %s", exc)
        return FixFlaggedResponse(message=_ai_failed_message(exc) if isinstance(exc, LLMError) else (
            "AI chưa sửa được chỗ này. Giáo án vẫn giữ nguyên, bạn bấm “Sửa” ở đúng chỗ đó để tự sửa."
        ))
    return FixFlaggedResponse(plan=updated_plan, snapshot=snapshot)


def _edit_exit_ticket(sid: str, plan: LessonPlan, instruction: str, client: Any) -> ChatEditResponse:
    decision = RouteDecision(action="clarify")
    if client is None or not plan.exit_ticket:
        message = "Giáo án này chưa có câu kiểm tra cuối giờ." if client is not None else _NO_AI_MESSAGE
        return ChatEditResponse(action="clarify", message=message, decision=decision)
    try:
        updated_plan, snapshot = _apply_ai_exit_edit(sid, plan, instruction, client=client)
    except (LLMError, ValueError, KeyError, RuntimeError) as exc:
        logger.warning("AI edit of the exit ticket failed, the plan stays as it was: %s", exc)
        return ChatEditResponse(action="clarify", message=_ai_failed_message(exc), decision=decision)
    return ChatEditResponse(
        action="edit_activity", message=_edited_message("Đã sửa câu kiểm tra cuối giờ.", snapshot),
        decision=decision, plan=updated_plan, snapshot=snapshot,
    )


@app.post("/api/plans/{plan_id}/chat-edit", response_model=ChatEditResponse)
def chat_edit_plan(
    plan_id: str,
    payload: ChatEditRequest,
    request: Request,
    response: Response,
):
    """Route a natural-language edit request to either local activity patch or confirmed global replan."""
    sid = session_id(request, response)
    plan = get_plan(sid, plan_id)
    _reject_personal_data(payload.text, *_profile_texts(payload.profile), *(payload.objectives or []))

    routing_req = RoutingRequest(
        mode="edit",
        text=payload.text,
        plan_id=plan.id,
        activity_id=payload.activity_id,
        lesson_id=payload.lesson_id,
        objectives=payload.objectives,
        profile=payload.profile,
    )
    if payload.exit_ticket:
        return _edit_exit_ticket(sid, plan, payload.text.strip(), getattr(request.app.state, "llm_client", None))
    decision: RouteDecision = (
        RouteDecision(action="replan")
        if payload.whole_plan
        else request.app.state.request_router.route(routing_req, plan)
    )

    if decision.action == "edit_activity" and decision.activity_id:
        target = next((act for act in plan.activities if act.id == decision.activity_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy hoạt động cần chỉnh sửa.")
        target_name = _activity_name(plan, target)

        client = getattr(request.app.state, "llm_client", None)
        if client is not None:
            try:
                updated_plan, saved_snapshot = _apply_ai_local_edit(
                    sid,
                    plan,
                    target,
                    payload.text.strip(),
                    client=client,
                )
                return ChatEditResponse(
                    action="edit_activity",
                    activity_id=target.id,
                    requires_confirmation=False,
                    message=_edited_message(f"Đã sửa {target_name}.", saved_snapshot),
                    decision=decision,
                    plan=updated_plan,
                    snapshot=saved_snapshot,
                )
            except (LLMError, ValueError, KeyError, RuntimeError) as exc:
                logger.warning("AI local edit failed, the plan stays as it was: %s", exc)
                return ChatEditResponse(
                    action="clarify",
                    activity_id=target.id,
                    message=_ai_failed_message(exc),
                    decision=decision,
                )

        if _CORRECTION_REQUEST_RE.search(_normalize_ascii(payload.text)):
            # A correction noted in the text corrects nothing.
            return ChatEditResponse(
                action="clarify",
                activity_id=target.id,
                message=_NO_AI_MESSAGE,
                decision=decision,
            )

        updated_desc = f"{target.description.rstrip()} [Điều chỉnh theo yêu cầu GV: {payload.text.strip()}]"
        updated_plan = _apply_activity_patch(
            plan,
            target.id,
            ActivityPatch(activity_id=target.id, description=updated_desc[:900]),
        )
        saved_snapshot = _snapshot_after_manual_edit(
            sid,
            updated_plan,
            target.id,
            [f"Ghi chú vào {target_name}: {payload.text.strip()}"],
        )
        return ChatEditResponse(
            action="edit_activity",
            activity_id=target.id,
            requires_confirmation=False,
            message=(
                f"Chưa cài AI nên yêu cầu chỉ được ghi chú vào {target_name}. "
                "Nội dung chưa được viết lại, bạn cần tự sửa phần này."
            ),
            decision=decision,
            plan=saved_snapshot.plan,
            snapshot=saved_snapshot,
        )

    if decision.action == "replan":
        if not payload.confirm_replan:
            return ChatEditResponse(
                action="replan",
                requires_confirmation=True,
                message=decision.message or REPLAN_NOTICE,
                decision=decision,
                plan=None,
                snapshot=None,
            )
        next_profile = payload.profile or plan.profile
        next_lesson = payload.lesson_id or plan.lesson_id or "B16"
        if getattr(request.app.state, "llm_client", None) is not None:
            saved_plan, saved_snapshot = _generate_plan_via_graph(
                sid,
                next_profile,
                lesson_id=next_lesson,
                custom_objectives=payload.objectives,
                natural_request=payload.text,
                parent_plan=plan,
            )
            return ChatEditResponse(
                action="replan",
                requires_confirmation=False,
                message="Đã soạn lại cả giáo án.",
                decision=decision,
                plan=saved_plan,
                snapshot=saved_snapshot,
            )

        replanned = _build_grounded_plan(
            next_profile,
            lesson_id=next_lesson,
            custom_objectives=payload.objectives,
            natural_request=payload.text,
        ).model_copy(update={"parent_id": plan.id})
        next_version = max((p.version for p in history.list(sid)), default=0) + 1
        saved_snapshot = history.save_version(
            sid,
            VersionSnapshot(
                version=next_version,
                plan=replanned.model_copy(update={"version": next_version}),
                patched_activity_ids=[act.id for act in replanned.activities],
                diff_summary=[f"Soạn lại cả giáo án: {payload.text.strip()}"],
            ),
        )
        return ChatEditResponse(
            action="replan",
            requires_confirmation=False,
            message="Đã soạn lại cả giáo án.",
            decision=decision,
            plan=saved_snapshot.plan,
            snapshot=saved_snapshot,
        )

    return ChatEditResponse(
        action="clarify",
        requires_confirmation=False,
        message=decision.message or "Vui lòng nêu rõ hoạt động cần sửa hoặc chọn hoạt động cụ thể.",
        decision=decision,
        plan=None,
        snapshot=None,
    )


# ---------------------------------------------------------------------------
# Export Endpoints (DOCX Teacher / DOCX Student / Markdown)
# ---------------------------------------------------------------------------


@app.get("/api/plans/{plan_id}/markdown", response_class=PlainTextResponse)
def download_markdown(
    plan_id: str,
    request: Request,
    include_answers: bool = Query(default=False),
):
    plan = get_plan(request.cookies.get("soan_toan_session", ""), plan_id)
    filename = build_export_filename(plan, "md", include_answers=include_answers)
    return PlainTextResponse(
        export_markdown(plan, include_answers=include_answers),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/plans/{plan_id}/export")
def download_export(
    plan_id: str,
    request: Request,
    fmt: Literal["docx", "md", "pdf"] = Query(default="docx"),
    include_answers: bool = Query(default=False),
    inline: bool = Query(default=False),
):
    """Export a validated LessonPlan as DOCX, PDF (Teacher/Student), or Markdown."""
    plan = get_plan(request.cookies.get("soan_toan_session", ""), plan_id)
    try:
        rendered = export_plan(plan, fmt=fmt, include_answers=include_answers)
    except NotImplementedError as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    filename = build_export_filename(plan, fmt, include_answers=include_answers)
    disposition = "inline" if inline else "attachment"
    headers = {"Content-Disposition": f'{disposition}; filename="{filename}"'}
    if fmt == "md":
        assert isinstance(rendered, str)
        return PlainTextResponse(
            rendered,
            media_type="text/markdown; charset=utf-8",
            headers=headers,
        )
    assert isinstance(rendered, bytes)
    if fmt == "pdf":
        return Response(
            content=rendered,
            media_type="application/pdf",
            headers=headers,
        )
    return Response(
        content=rendered,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers=headers,
    )


# ---------------------------------------------------------------------------
# Textbook Q&A Endpoint (Scoped Lesson or Whole 6-Chapter Corpus)
# ---------------------------------------------------------------------------


def _offline_rag_qa(
    question_text: str,
    lesson_id: str | None,
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Grounded offline Q&A using TV1's FAISS retriever with verified citations & abstention."""
    turns_used = len(history or [])
    oos_reason = _detect_out_of_scope_reason(question_text)
    if oos_reason is not None:
        abstain_text = f"{ABSTAIN_FALLBACK_MESSAGE} (Lý do: {oos_reason}.)"
        return {
            "text": abstain_text,
            "answer": abstain_text,
            "abstained": True,
            "source": None,
            "citations": [],
            "scoped_lesson_id": lesson_id,
            "history_turns_used": turns_used,
        }

    retrieval_query = _build_history_retrieval_query(question_text, history)

    # Preserve B16 demo exact phrasing only for single-turn queries without history
    demo = (
        answer_demo_question(question_text)
        if not history and lesson_id in (None, "B16")
        else None
    )

    try:
        retriever = get_default_retriever()
        if lesson_id is not None:
            try:
                scoped_ctx = retrieve_context(lesson_id)
            except (KeyError, ValueError):
                return {
                    "text": ABSTAIN_FALLBACK_MESSAGE,
                    "answer": ABSTAIN_FALLBACK_MESSAGE,
                    "abstained": True,
                    "source": None,
                    "citations": [],
                    "scoped_lesson_id": lesson_id,
                    "history_turns_used": turns_used,
                }
            hits = retriever.search_chunks(
                retrieval_query,
                allowed_lesson_ids=scoped_ctx.allowed_lesson_ids,
                top_k=3,
            )
            if not hits:
                hits = list(scoped_ctx.current_lesson_chunks[:2])
        else:
            hits = retriever.search_chunks(retrieval_query, allowed_lesson_ids=None, top_k=3)
    except Exception as exc:
        logger.warning("Offline retriever unavailable in /api/qa: %s", exc)
        hits = []

    if demo and demo.get("source") is not None:
        citations = [
            ChatCitation(
                chunk_id=c.chunk_id,
                lesson_id=c.lesson_id,
                printed_page=c.printed_page,
                quote=c.content_md[:180],
            ).model_dump(mode="json")
            for c in hits[:2]
        ]
        return {
            "text": demo["text"],
            "answer": demo["text"],
            "abstained": False,
            "source": demo["source"],
            "citations": citations,
            "scoped_lesson_id": lesson_id,
            "history_turns_used": turns_used,
        }

    if not hits:
        return {
            "text": ABSTAIN_FALLBACK_MESSAGE,
            "answer": ABSTAIN_FALLBACK_MESSAGE,
            "abstained": True,
            "source": None,
            "citations": [],
            "scoped_lesson_id": lesson_id,
            "history_turns_used": turns_used,
        }

    top = hits[0]
    snippets = [f"• {c.content_md.strip()}" for c in hits[:2]]
    # Without an LLM nothing judges relevance, so do not present the nearest excerpts as an answer.
    answer_text = (
        "Hiện chưa dùng được AI để trả lời. Dưới đây là đoạn SGK Toán 10 KNTT gần nhất với câu hỏi, "
        "có thể chưa đúng ý bạn cần:\n" + "\n".join(snippets)
    )
    citations = [
        ChatCitation(
            chunk_id=c.chunk_id,
            lesson_id=c.lesson_id,
            printed_page=c.printed_page,
            quote=c.content_md[:180],
        ).model_dump(mode="json")
        for c in hits[:3]
    ]
    source_summary = f"SGK Toán 10 KNTT · Tập {top.volume} · Chương {top.chapter} · {top.lesson_id} (Trang {top.printed_page})"
    return {
        "text": answer_text,
        "answer": answer_text,
        "abstained": False,
        "source": source_summary,
        "citations": citations,
        "scoped_lesson_id": lesson_id,
        "history_turns_used": turns_used,
    }


@app.post("/api/qa")
def ask(question: QARequest, request: Request):
    _reject_personal_data(question.text, *(turn.content for turn in question.history if turn.role == "user"))
    history_payload = [{"role": t.role, "content": t.content} for t in question.history]
    turns_used = len(history_payload)
    client = getattr(request.app.state, "llm_client", None)

    def ask_ai(lesson_id: str | None) -> ChatAnswer:
        if history_payload:
            return answer_qa_with_history(question.text, history=history_payload, lesson_id=lesson_id)
        return answer_qa(question.text, lesson_id=lesson_id)

    if client is not None:
        try:
            found_elsewhere = False
            with qa_llm_override(client):
                result = ask_ai(question.lesson_id)
                if (
                    result.abstained
                    and question.lesson_id in _load_syllabus_map()
                    and _detect_out_of_scope_reason(question.text) is None
                ):
                    # The teacher may ask about another lesson than the selected one, and the textbook has it.
                    wider = ask_ai(None)
                    if not wider.abstained:
                        result, found_elsewhere = wider, True
            source_summary = None
            if result.citations:
                first = result.citations[0]
                page_txt = f" · Trang {first.printed_page}" if first.printed_page else ""
                source_summary = f"{first.chunk_id} ({first.lesson_id}{page_txt})"
            return {
                "text": result.answer,
                "answer": result.answer,
                "abstained": result.abstained,
                "source": source_summary,
                "citations": [cit.model_dump(mode="json") for cit in result.citations],
                "scoped_lesson_id": result.scoped_lesson_id,
                "found_elsewhere": found_elsewhere,
                "history_turns_used": turns_used,
            }
        except Exception as exc:
            logger.warning("LLM Q&A failed, falling back to grounded offline retrieval: %s", exc)
    return _offline_rag_qa(question.text, question.lesson_id, history=history_payload)


@app.post("/api/route", response_model=RouteDecision)
def route_request(payload: RoutingRequest, request: Request, response: Response):
    _reject_personal_data(payload.text, *_profile_texts(payload.profile), *(payload.objectives or []))
    plan = None
    if payload.plan_id and payload.mode in ("edit", "free"):
        plan = get_plan(session_id(request, response), payload.plan_id)
    return request.app.state.request_router.route(payload, plan)
