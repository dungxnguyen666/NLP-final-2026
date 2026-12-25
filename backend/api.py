"""Serve the React workspace and its same-origin JSON API (TV4 Week 2)."""

from __future__ import annotations

import logging
import math
import re
from contextlib import asynccontextmanager
from pathlib import Path
from time import perf_counter
from typing import Any, Literal
from unicodedata import normalize
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import validators
from .agents import critic, designer
from .bloom import BLOOM_MOET_NOTE, build_bloom_matrix, build_bloom_rubric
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
    confirm_replan: bool = False


class PlanManualEdit(BaseModel):
    """Partial plan-level inline edit payload from the live DOCX preview editor."""

    title: str | None = None
    objectives: list[str] | None = None
    shared_core_task: str | None = None
    answer: str | None = None
    pivot_rules: list[str] | None = None
    exit_ticket: list[BloomAssessmentItem] | None = None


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


_TIME_REQUEST_RE = re.compile(r"phút|thời\s+(?:lượng|gian)|rút\s+ngắn|kéo\s+dài", re.IGNORECASE)


def _editable_activity_fields(instruction: str) -> tuple[str, ...]:
    """Fields one AI edit may change. Minutes stay fixed unless asked for, so the lesson keeps its length."""
    fields = ("description", "teacher_action", "student_action", "expected_product", "tiers")
    return (*fields, "minutes") if _TIME_REQUEST_RE.search(normalize("NFC", instruction)) else fields


def _apply_ai_local_edit(
    sid: str,
    plan: LessonPlan,
    target: Activity,
    instruction: str,
    *,
    client: Any,
) -> tuple[LessonPlan | None, VersionSnapshot | None, bool, str | None]:
    """Use Designer surgical patch + Validators/SymPy + Critic on a single local activity edit."""
    started = perf_counter()
    usage_before = getattr(client, "token_usage", TokenUsage())
    if not isinstance(usage_before, TokenUsage):
        usage_before = TokenUsage()

    directive_issues = [
        Issue(
            severity="major",
            source="critic",
            code="TEACHER_EDIT",
            activity_id=target.id,
            field_path=field,
            evidence=f"Yêu cầu chỉnh sửa cục bộ của giáo viên: {instruction}",
            suggestion=instruction,
        )
        for field in _editable_activity_fields(instruction)
    ]
    teacher_review = ReviewResult(
        passed=False,
        blocking_count=1,
        quality_score=70.0,
        issues=directive_issues,
    )
    patch = designer.patch_lesson_plan(plan, teacher_review, [], llm=client)
    if patch.requires_replan:
        return None, None, True, patch.reason

    candidate = merge_allowed_fields(plan, patch)
    if candidate is plan:
        raise ValueError("Patch produced no changes.")

    hard_issues: list[Issue] = []
    math_results: list[Any] = []
    review: ReviewResult | None = None

    syllabus_map = _load_syllabus_map()
    if plan.lesson_id and plan.lesson_id in syllabus_map:
        context = retrieve_context(plan.lesson_id, plan.profile)
        spec = _build_local_edit_spec(candidate, context)
        hard_issues, math_results = validators.run_validators_with_math(candidate, spec, context)
        review = critic.review_lesson_plan(candidate, spec, context, hard_issues, llm=client)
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
        warnings.insert(0, "Giáo án sau chỉnh sửa cục bộ còn cảnh báo cần giáo viên rà soát.")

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
            patched_activity_ids=[target.id],
            diff_summary=[f"Chỉnh sửa cục bộ AI hoạt động '{target.id}': {instruction}"],
        ),
    )

    usage_after = getattr(client, "token_usage", TokenUsage())
    if not isinstance(usage_after, TokenUsage):
        usage_after = TokenUsage()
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
    return saved_snapshot.plan, saved_snapshot, False, None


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
    return {"matrix": build_bloom_matrix(plan), "rubric": build_bloom_rubric(plan), "note": BLOOM_MOET_NOTE}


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
    patch: ActivityPatch,
    request: Request,
    response: Response,
):
    session = session_id(request, response)
    plan = get_plan(session, plan_id)
    _reject_personal_data(
        patch.description, patch.teacher_action, patch.student_action, patch.expected_product, patch.shared_core,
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
    decision: RouteDecision = request.app.state.request_router.route(routing_req, plan)

    if decision.action == "edit_activity" and decision.activity_id:
        target = next((act for act in plan.activities if act.id == decision.activity_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy hoạt động cần chỉnh sửa.")

        client = getattr(request.app.state, "llm_client", None)
        if client is not None:
            try:
                updated_plan, saved_snapshot, needs_replan, replan_reason = _apply_ai_local_edit(
                    sid,
                    plan,
                    target,
                    payload.text.strip(),
                    client=client,
                )
                if needs_replan:
                    replan_decision = decision.model_copy(update={"action": "replan"})
                    return ChatEditResponse(
                        action="replan",
                        activity_id=target.id,
                        requires_confirmation=True,
                        message=replan_reason
                        or "Yêu cầu chỉnh sửa vượt phạm vi cục bộ và cần tái lập toàn cục giáo án. Vui lòng xác nhận.",
                        decision=replan_decision,
                        plan=None,
                        snapshot=None,
                    )
                assert updated_plan is not None and saved_snapshot is not None
                return ChatEditResponse(
                    action="edit_activity",
                    activity_id=target.id,
                    requires_confirmation=False,
                    message=f"Đã chỉnh sửa cục bộ hoạt động '{target.title}' qua AI & kiểm định, lưu phiên bản v{saved_snapshot.version}.",
                    decision=decision,
                    plan=updated_plan,
                    snapshot=saved_snapshot,
                )
            except (LLMError, ValueError, KeyError, RuntimeError) as exc:
                logger.warning("AI local edit failed, falling back to deterministic patch: %s", exc)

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
            [f"Chỉnh sửa cục bộ hoạt động '{target.id}': {payload.text.strip()}"],
        )
        return ChatEditResponse(
            action="edit_activity",
            activity_id=target.id,
            requires_confirmation=False,
            message=(
                f"Đã ghi chú yêu cầu vào hoạt động '{target.title}' và lưu bản nháp v{saved_snapshot.version}. "
                "AI chưa viết lại nội dung, giáo viên cần tự chỉnh phần này."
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
                message=(
                    decision.message
                    or "Yêu cầu này làm thay đổi bài học, mục tiêu hoặc cấu hình toàn lớp và cần tái lập toàn cục giáo án. Vui lòng xác nhận để tạo lại."
                ),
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
                message=f"Đã tái lập toàn cục giáo án qua Multi-Agent và lưu phiên bản v{saved_snapshot.version}.",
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
                diff_summary=[f"Tái lập toàn cục giáo án ({next_lesson}): {payload.text.strip()}"],
            ),
        )
        return ChatEditResponse(
            action="replan",
            requires_confirmation=False,
            message=f"Đã tái lập toàn cục giáo án và lưu phiên bản v{saved_snapshot.version}.",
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
    if client is not None:
        try:
            with qa_llm_override(client):
                if history_payload:
                    result = answer_qa_with_history(
                        question.text,
                        history=history_payload,
                        lesson_id=question.lesson_id,
                    )
                else:
                    result = answer_qa(question.text, lesson_id=question.lesson_id)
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
