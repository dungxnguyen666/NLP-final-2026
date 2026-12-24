"""DOCX and Markdown export from a single validated LessonPlan JSON (TV4).

Design rules:
- Single source of truth: renders strictly from the validated ``LessonPlan`` JSON
  without invoking any LLM.
- Strict teacher/student separation: when ``include_answers=False``, neither
  ``plan.answer`` nor any ``TierTask.answer`` or ``verification`` payload is ever
  written into the Markdown or DOCX output.
- Locked Step 0 bridge signature: ``export_plan(plan, fmt="md", *, include_answers=True)``.
"""

from __future__ import annotations

import base64
import html
import io
import logging
import os
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Callable, Mapping, Sequence

import matplotlib
import pymupdf
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt, RGBColor

from .bloom import (
    BLOOM_MOET_NOTE,
    build_bloom_matrix,
    build_bloom_rubric,
    format_bloom_badge,
    resolve_tier_bloom,
)
from .ingest import DEFAULT_SYLLABUS_PATH, load_syllabus
from .math_verifier import verify_plan_math
from .omml import (
    latex_to_omml_element,
    prepare_latex_for_typeset,
    replace_paren_sqrt_to_latex,
)
from .pdf_renderer import (
    find_katex_dist_dir,
    is_chromium_katex_available,
    render_html_to_pdf_chromium,
)
from .plotter import render_plot
from .quality_gate import math_coverage_note
from .schemas import (
    Activity,
    ExportFormat,
    FiniteSetSpec,
    LessonPlan,
    LinearInequalityPointSpec,
    MathVerificationSpec,
    QuadraticRootsSpec,
    QuadraticVertexSpec,
    RetrievedContext,
    SampleStatsSpec,
    TextbookChunk,
    TierName,
    TierTask,
    _parse_rational,
)
from .student_safety import student_safe_plan
from .validators import map_citation_pages

logger = logging.getLogger(__name__)
REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CHUNKS_PATH = REPO_ROOT / "data" / "chunks.jsonl"

TIER_LABELS: dict[TierName, tuple[str, str]] = {
    "support": ("A", "Hỗ trợ"),
    "standard": ("B", "Tiêu chuẩn"),
    "extension": ("C", "Mở rộng"),
}
TIER_ORDER: tuple[TierName, ...] = ("support", "standard", "extension")

BLOCK_TYPE_LABELS: dict[str, str] = {
    "definition": "Định nghĩa",
    "theorem": "Định lí / Công thức",
    "worked_example": "Ví dụ mẫu",
    "activity": "Hoạt động",
    "exercise": "Bài tập",
    "table": "Bảng",
    "figure": "Hình / Đồ thị",
    "review_note": "Tổng kết ôn tập",
}

REVIEW_STATUS_LABELS: dict[str, str] = {
    "VERIFIED": "ĐÃ QUA KIỂM ĐỊNH TỰ ĐỘNG",
    "DRAFT": "BẢN NHÁP",
    "NEEDS_REVIEW": "CẦN GIÁO VIÊN RÀ SOÁT",
}

_PLOTTABLE_SPEC_TYPES = (
    QuadraticVertexSpec,
    QuadraticRootsSpec,
    FiniteSetSpec,
    SampleStatsSpec,
    LinearInequalityPointSpec,
)

_PLOT_TYPE_LABELS: dict[str, str] = {
    "quadratic_vertex": "Đồ thị hàm số bậc hai (Parabol)",
    "quadratic_roots": "Đồ thị hàm số bậc hai (Parabol)",
    "finite_set": "Biểu diễn phép toán tập hợp trên trục số",
    "sample_stats": "Biểu đồ phân bố và hộp thống kê",
    "linear_inequality_point": "Miền nghiệm bất phương trình bậc nhất hai ẩn",
}

_CHUNK_ID_PARSE_RE = re.compile(r"^T(?P<vol>[12])_(?P<lesson>B\d{2}|C\d{2})_(?P<kind>[A-Z]+\d{2})$")
_TERSE_SOURCE_RE = re.compile(r"^(?:T[12]_)?(?:B\d{2}|C\d{2}(?:_REV)?)$", re.IGNORECASE)
_WARNING_CODE_PREFIX_RE = re.compile(r"^([A-Z][A-Z0-9_]+)\s*:\s*")

_EXPORT_WARNING_MESSAGES: dict[str, str] = {
    "TIME_BUDGET_EXCEEDED": (
        "Tổng thời lượng hoạt động và thời gian đệm đang vượt ngân sách tiết học — giáo viên có thể rút ngắn một hoạt động."
    ),
    "INSUFFICIENT_BUFFER": (
        "Thời gian đệm dự phòng hơi ít — nên chừa thêm vài phút để xử lý tình huống trên lớp."
    ),
    "MATH_VERIFICATION_ERROR": (
        "Không kiểm chứng tự động được một biểu thức toán — giáo viên vui lòng soát thủ công câu đó."
    ),
    "MATH_TASK_SPEC_MISMATCH": (
        "Đề bài và thông số kiểm chứng toán chưa hoàn toàn khớp — giáo viên vui lòng đối chiếu lại đáp án."
    ),
    "WORKFLOW_PATCH": (
        "Bước tự động tinh chỉnh gặp gián đoạn kết nối API; hệ thống giữ lại bản đã đánh giá tốt nhất để giáo viên rà soát."
    ),
    "WORKFLOW_REVIEW": (
        "Bước phản biện tự động chưa hoàn tất do gián đoạn API; giáo án vẫn sẵn sàng nhưng nên soát nhanh trước khi lên lớp."
    ),
    "SCOPE_KEYWORD_WARNING": (
        "Có từ khóa có thể vượt nhẹ phạm vi chương trình hiện tại — vui lòng rà lại nội dung."
    ),
    "UNCOVERED_OBJECTIVE": (
        "Một số mục tiêu bài học chưa được phủ đầy đủ trong các hoạt động — nên bổ sung nếu cần."
    ),
    "UNKNOWN_OBJECTIVE_ID": (
        "Liên kết mã mục tiêu bài học có chỗ chưa đồng bộ — vui lòng kiểm tra mục I. Mục tiêu."
    ),
    "INVALID_CITATION": (
        "Một vài trích dẫn nguồn SGK chưa hợp lệ — vui lòng kiểm tra bảng nguồn SGK ở cuối giáo án."
    ),
    "ANSWER_LEAK_IN_STUDENT_TEXT": (
        "Có gợi ý hoặc đề bài ghi sẵn đáp án — hệ thống đã ẩn câu đó trong phiếu học sinh, giáo viên nên viết lại."
    ),
}

_VOLUME_1_LESSONS = frozenset({"B01", "B02", "B03", "B04", "B12", "B13", "B14", "C01_REV", "C02_REV", "C05_REV"})
_VOLUME_2_LESSONS = frozenset(
    {"B15", "B16", "B17", "B18", "B23", "B24", "B25", "B26", "B27", "C06_REV", "C08_REV", "C09_REV"}
)


@lru_cache(maxsize=1)
def _cached_syllabus_lookup() -> dict[str, object]:
    try:
        return load_syllabus(DEFAULT_SYLLABUS_PATH)
    except Exception:
        return {}


def _clean_display_title(title: str | None) -> str:
    """Normalize Vietnamese NFC text and drop accidental duplicate adjacent combining marks."""
    text = unicodedata.normalize("NFC", str(title or "").strip())
    out: list[str] = []
    prev_combining = False
    for ch in text:
        if unicodedata.combining(ch):
            if prev_combining:
                continue
            prev_combining = True
        else:
            prev_combining = False
        out.append(ch)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _resolve_source_display(
    plan: LessonPlan,
    chunk_lookup: Mapping[str, TextbookChunk] | None = None,
) -> str:
    """Resolve terse source labels (e.g. ``T2_B16``) to full official KNTT textbook metadata."""
    raw = str(plan.source or "").strip()
    is_terse = (
        not raw
        or len(raw) < 18
        or bool(_TERSE_SOURCE_RE.match(raw))
        or raw.lower().startswith("từ sgk")
    )
    if not is_terse:
        return raw

    lesson_id = (plan.lesson_id or "").strip().upper()
    if not lesson_id and raw:
        m = re.search(r"(B\d{2}|C\d{2}(?:_REV)?)", raw, re.IGNORECASE)
        if m:
            lesson_id = m.group(1).upper()

    entry = _cached_syllabus_lookup().get(lesson_id)
    if entry is not None:
        title = _clean_display_title(getattr(entry, "title", ""))
        vol = getattr(entry, "volume", 2)
        chap = getattr(entry, "chapter", "")
        order = getattr(entry, "lesson_order", None)
        if lesson_id.endswith("_REV"):
            return f"Toán 10 · Kết nối tri thức với cuộc sống · Tập {vol} · Chương {chap} · {title}"
        label = f"Bài {order}: {title}" if order is not None else f"{lesson_id}: {title}"
        return f"Toán 10 · Kết nối tri thức với cuộc sống · Tập {vol} · Chương {chap} · {label}"

    if chunk_lookup:
        for cid in plan.source_chunk_ids:
            chk = chunk_lookup.get(cid)
            if chk is not None:
                return f"Toán 10 · Kết nối tri thức với cuộc sống · Tập {chk.volume} · Chương {chk.chapter} · {chk.lesson_id}"
    return raw or "Toán 10 · Kết nối tri thức với cuộc sống"


def _summarize_export_warnings(warnings: Sequence[str] | None, review_status: str) -> list[str]:
    """Group and translate raw technical warning codes into concise teacher-facing Vietnamese."""
    raw_list = list(warnings or [])
    unsupported_count = 0
    seen_codes: set[str] = set()
    summarized: list[str] = []

    for raw in raw_list:
        text = str(raw or "").strip()
        if not text:
            continue
        if "giáo án chưa qua đầy đủ kiểm định" in text.lower():
            continue
        match = _WARNING_CODE_PREFIX_RE.match(text)
        if not match:
            if text not in summarized:
                summarized.append(text)
            continue

        code = match.group(1)
        detail = text[match.end() :].strip()
        if code == "MATH_VERIFICATION_UNSUPPORTED":
            unsupported_count += 1
            continue
        if code == "MATH_VERIFICATION_FAILED":
            core = re.split(r"\s*(?:Cập nhật đáp án và verification|Tự giải lại đề trước khi sửa)", detail, maxsplit=1)[0].strip()
            msg = f"Phát hiện phép tính sai lệch so với SymPy: {core}" if core else "Phát hiện phép tính sai lệch so với kiểm chứng SymPy."
            if msg not in summarized:
                summarized.append(msg)
            seen_codes.add(code)
            continue
        if code in seen_codes:
            continue
        seen_codes.add(code)
        summarized.append(_EXPORT_WARNING_MESSAGES.get(code, detail or text))

    if unsupported_count > 0:
        summarized.append(
            f"Có {unsupported_count} nhiệm vụ mở/thực tế chưa thuộc dạng kiểm chứng tự động SymPy — giáo viên vui lòng soát nhanh đáp án."
        )

    if not summarized and review_status == "NEEDS_REVIEW":
        return ["Giáo án đã sẵn sàng nhưng cần giáo viên soát nhanh trước khi lên lớp."]
    return summarized


def _is_meta_placeholder_answer(answer: str | None) -> bool:
    """Detect obvious LLM meta-placeholder text in ``plan.answer`` so real answers stay intact."""
    lowered = str(answer or "").strip().lower()
    if not lowered:
        return False
    return any(
        marker in lowered
        for marker in ("trường answer", "trong từng tier", "field answer", "see tier")
    )


def load_chunk_lookup(chunks_path: Path | str | None = None) -> dict[str, TextbookChunk]:
    """Load chunk metadata keyed by ``chunk_id`` for printed-page citation resolution."""
    path = Path(chunks_path) if chunks_path is not None else DEFAULT_CHUNKS_PATH
    if not path.is_file():
        return {}
    lookup: dict[str, TextbookChunk] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        chunk = TextbookChunk.model_validate_json(line)
        lookup[chunk.chunk_id] = chunk
    return lookup


def _infer_volume_tag(plan: LessonPlan) -> str:
    lesson_id = (plan.lesson_id or "").strip().upper()
    if lesson_id in _VOLUME_1_LESSONS:
        return "T1"
    if lesson_id in _VOLUME_2_LESSONS:
        return "T2"
    if "Tập 1" in plan.source:
        return "T1"
    if "Tập 2" in plan.source:
        return "T2"
    for cid in plan.source_chunk_ids:
        match = _CHUNK_ID_PARSE_RE.match(cid)
        if match:
            return f"T{match.group('vol')}"
    return "T2"


def build_export_filename(
    plan: LessonPlan,
    fmt: ExportFormat = "docx",
    *,
    include_answers: bool = True,
) -> str:
    """Build standardized filename such as ``Toan10_T2_B16_Giao_an_v2.docx``."""
    vol = _infer_volume_tag(plan)
    raw_lesson = (plan.lesson_id or "Lesson").strip()
    safe_lesson = re.sub(r"[^A-Za-z0-9_]+", "_", raw_lesson).strip("_") or "Lesson"
    doc_kind = "Giao_an" if include_answers else "Phieu_hoc_tap"
    ext = "md" if fmt == "md" else fmt
    return f"Toan10_{vol}_{safe_lesson}_{doc_kind}_v{plan.version}.{ext}"


def _collect_source_chunk_ids(plan: LessonPlan) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []

    def add(ids: Sequence[str]) -> None:
        for cid in ids:
            if cid and cid not in seen:
                seen.add(cid)
                ordered.append(cid)

    add(plan.source_chunk_ids)
    for act in plan.activities:
        add(act.source_chunk_ids)
        for task in act.tiers:
            add(task.source_chunk_ids)
    for item in plan.exit_ticket:
        add(item.source_chunk_ids)
    return ordered


def _status_banner_lines(plan: LessonPlan) -> list[str]:
    """Explain the review status to the teacher, including what SymPy did not check."""
    lines = _summarize_export_warnings(plan.warnings, plan.review_status)
    if plan.review_status == "DRAFT" and not lines:
        lines.append("Bản nháp chưa qua kiểm định. Giáo viên cần rà soát trước khi dùng.")
    lines.append(math_coverage_note(plan, verify_plan_math(plan)))
    return lines


def _resolve_citation_page_map(
    plan: LessonPlan,
    chunk_lookup: Mapping[str, TextbookChunk],
) -> dict[str, int]:
    """Delegate verified ``chunk_id -> printed_page`` mapping to ``validators.map_citation_pages``."""
    if not chunk_lookup:
        return {}
    lesson_id = (plan.lesson_id or "UNKNOWN").strip() or "UNKNOWN"
    context = RetrievedContext(
        lesson_id=lesson_id,
        current_lesson_chunks=list(chunk_lookup.values()),
    )
    return map_citation_pages(plan, context)


def _describe_source_chunk(
    chunk_id: str,
    chunk_lookup: Mapping[str, TextbookChunk],
    citation_pages: Mapping[str, int] | None = None,
) -> tuple[str, str, str]:
    """Return ``(chunk_id, location_label, page_label)`` strictly from metadata."""
    chunk = chunk_lookup.get(chunk_id)
    verified_page = (
        citation_pages.get(chunk_id)
        if citation_pages is not None
        else (chunk.printed_page if chunk is not None else None)
    )
    if chunk is not None:
        kind = BLOCK_TYPE_LABELS.get(chunk.block_type, chunk.block_type)
        location = f"Tập {chunk.volume} · Chương {chunk.chapter} · {chunk.lesson_id} ({kind})"
        page = f"Trang {verified_page}" if verified_page is not None else "Chưa rõ trang"
        return chunk_id, location, page

    match = _CHUNK_ID_PARSE_RE.match(chunk_id)
    if match:
        location = f"Tập {match.group('vol')} · {match.group('lesson')}"
        page = f"Trang {verified_page}" if verified_page is not None else "Theo mục lục SGK"
        return chunk_id, location, page
    page = f"Trang {verified_page}" if verified_page is not None else "—"
    return chunk_id, "Nguồn SGK Toán 10 KNTT", page


def _collect_tiered_tasks(
    plan: LessonPlan,
) -> dict[TierName, list[tuple[Activity, TierTask]]]:
    grouped: dict[TierName, list[tuple[Activity, TierTask]]] = {tier: [] for tier in TIER_ORDER}
    for act in plan.activities:
        for task in act.tiers:
            if task.tier in grouped:
                grouped[task.tier].append((act, task))
    return grouped


def _has_structured_tiers(grouped: Mapping[TierName, list[tuple[Activity, TierTask]]]) -> bool:
    return any(bool(items) for items in grouped.values())


def _format_profile_summary(plan: LessonPlan) -> list[str]:
    p = plan.profile
    equipment = ", ".join(p.effective_equipment) if p.effective_equipment else "Bảng lớp"
    gaps = ", ".join(p.effective_learning_gaps) if p.effective_learning_gaps else "Không có"
    duration_line = f"{p.duration_min} phút"
    if plan.buffer_min > 0:
        duration_line += f" (gồm {plan.buffer_min} phút đệm)"
    return [
        f"Thời lượng: {duration_line}",
        f"Sĩ số: {p.class_size} học sinh",
        f"Phân bố 3 nhóm: Hỗ trợ {p.support_pct}% · Tiêu chuẩn {p.standard_pct}% · Mở rộng {p.extension_pct}%",
        f"Thiết bị: {equipment}",
        f"Kiến thức nền cần ôn: {gaps}",
    ]


# ---------------------------------------------------------------------------
# Locked Step 0 Bridge Interface (DO NOT change parameter names or order)
# ---------------------------------------------------------------------------


def export_plan(
    plan: LessonPlan,
    fmt: ExportFormat = "md",
    *,
    include_answers: bool = False,
) -> bytes | str:
    """Export a validated LessonPlan into Markdown, DOCX, or PDF without calling an LLM.

    The student edition is the default, so forgetting the flag can never hand out the answer key.
    """
    if fmt == "md":
        return export_markdown(plan, include_answers=include_answers)
    if fmt == "docx":
        return export_docx(plan, include_answers=include_answers)
    if fmt == "pdf":
        return export_pdf(plan, include_answers=include_answers)
    raise ValueError(f"Unsupported export format: {fmt!r}")


# ---------------------------------------------------------------------------
# Markdown Exporter (P0 — preserves LaTeX formulas)
# ---------------------------------------------------------------------------


def export_markdown(
    plan: LessonPlan,
    *,
    include_answers: bool = True,
    chunk_lookup: Mapping[str, TextbookChunk] | None = None,
) -> str:
    """Render a LessonPlan into clean Markdown with optional teacher answer key."""
    if not include_answers:
        plan = student_safe_plan(plan)
    lookup = chunk_lookup if chunk_lookup is not None else load_chunk_lookup()
    grouped_tiers = _collect_tiered_tasks(plan)
    has_tiers = _has_structured_tiers(grouped_tiers)

    lines: list[str] = [
        f"# {plan.title}",
        "",
        plan.source,
        "",
        f"{plan.profile.duration_min} phút · {plan.profile.class_size} học sinh · Phiên bản v{plan.version}",
    ]

    if include_answers:
        status_label = REVIEW_STATUS_LABELS.get(plan.review_status, plan.review_status)
        lines.extend(["", f"**Trạng thái kiểm chứng:** {status_label}"])
        lines.extend(["", "> **Ghi chú rà soát:**"])
        lines.extend(f"> - {line}" for line in _status_banner_lines(plan))

        lines.extend(["", "## Thông tin lớp học", ""])
        lines.extend(f"- {item}" for item in _format_profile_summary(plan))

    lines.extend(["", "## Mục tiêu", ""])
    lines.extend(f"- {objective}" for objective in plan.objectives)

    if plan.shared_core_task:
        lines.extend(["", "## Nhiệm vụ trọng tâm chung (Shared Core)", "", plan.shared_core_task])

    if include_answers:
        lines.extend(["", "## Tiến trình"])
        total_minutes = 0
        for activity in plan.activities:
            total_minutes += activity.minutes
            lines.extend(
                [
                    "",
                    f"### {activity.phase} — {activity.title} ({activity.minutes} phút)",
                    "",
                ]
            )
            if activity.description:
                lines.append(activity.description)
            if activity.teacher_action:
                lines.append(f"- **Hoạt động GV:** {activity.teacher_action}")
            if activity.student_action:
                lines.append(f"- **Hoạt động HS:** {activity.student_action}")
            if activity.expected_product:
                lines.append(f"- **Sản phẩm dự kiến:** {activity.expected_product}")
            if activity.objective_ids:
                lines.append(f"- **Mục tiêu liên kết:** {', '.join(activity.objective_ids)}")
            if activity.source_chunk_ids:
                lines.append(f"- **Nguồn SGK:** {', '.join(activity.source_chunk_ids)}")
        lines.extend(
            [
                "",
                f"*Tổng thời lượng hoạt động: {total_minutes} phút + Đệm: {plan.buffer_min} phút / Ngân sách: {plan.profile.duration_min} phút.*",
            ]
        )

    if include_answers:
        matrix_rows = build_bloom_matrix(plan)
        if matrix_rows:
            lines.extend(["", "## Ma trận mục tiêu × Thang đo Bloom (2001)", ""])
            lines.append("| Mục tiêu | Mức nhận thức | Bậc Bloom | Hoạt động / Tầng | Tiêu chí đạt |")
            lines.append("|---|---|---|---|---|")
            for row in matrix_rows:
                lines.append(
                    f"| {row['objective']} | {row['moet_level']} | {row['bloom_label']} | "
                    f"{row['activities_or_tiers']} | {row['assessment_criteria']} |"
                )
            lines.extend(["", f"*{BLOOM_MOET_NOTE}*"])

    lines.extend(["", "## Phiếu phân hóa"])
    if has_tiers:
        for tier in TIER_ORDER:
            items = grouped_tiers[tier]
            if not items:
                continue
            code, label = TIER_LABELS[tier]
            lines.extend(["", f"### Mức {code} — {label}"])
            for act, task in items:
                bloom_badge = format_bloom_badge(resolve_tier_bloom(task))
                lines.append(f"- **Mức độ nhận thức:** {bloom_badge}")
                if act.shared_core:
                    lines.append(f"- **Nhiệm vụ chung:** {act.shared_core}")
                lines.append(f"- **Yêu cầu:** {task.task}")
                if task.hints:
                    lines.append("- **Gợi ý:**")
                    lines.extend(f"  - {hint}" for hint in task.hints)
                if task.expected_product and include_answers:
                    lines.append(f"- **Sản phẩm dự kiến:** {task.expected_product}")
    else:
        lines.append("")
        lines.extend(f"- {task}" for task in plan.worksheet)

    if plan.exit_ticket:
        lines.extend(["", "## Phiếu kiểm tra nhanh cuối giờ (Exit Ticket — 3–5 phút)", ""])
        for idx, item in enumerate(plan.exit_ticket, start=1):
            badge = format_bloom_badge(item.bloom_level)
            lines.append(f"**{item.id or f'ET{idx}'} [{badge}]:** {item.question}")
            for opt in item.options:
                lines.append(f"- {opt}")
            lines.append("")

    if include_answers and plan.pivot_rules:
        lines.extend(["", "## Phương án điều phối linh hoạt (Live Pivot)", ""])
        lines.extend(f"- {rule}" for rule in plan.pivot_rules)

    if include_answers:
        rubric_rows = build_bloom_rubric(plan)
        if rubric_rows:
            lines.extend(["", "## Rubric đánh giá nhanh theo 3 mức", ""])
            lines.append("| Mức độ | Bậc Bloom | Tiêu chí đánh giá | Định hướng tiếp theo |")
            lines.append("|---|---|---|---|")
            for row in rubric_rows:
                lines.append(
                    f"| {row['level']} | {row['bloom_range']} | {row['criteria']} | {row['next_step']} |"
                )

    if include_answers:
        lines.extend(["", "## Đáp án dành cho giáo viên", ""])
        if plan.answer:
            lines.append(plan.answer)
        if has_tiers:
            for tier in TIER_ORDER:
                items = grouped_tiers[tier]
                if not items:
                    continue
                code, label = TIER_LABELS[tier]
                lines.extend(["", f"### Đáp án mức {code} — {label}", ""])
                for _, task in items:
                    lines.append(f"- {task.answer}")
        if plan.exit_ticket:
            lines.extend(["", "### Đáp án Phiếu kiểm tra nhanh (Exit Ticket)", ""])
            for idx, item in enumerate(plan.exit_ticket, start=1):
                lines.append(f"- **{item.id or f'ET{idx}'}:** {item.answer}")

        source_ids = _collect_source_chunk_ids(plan)
        if source_ids:
            citation_pages = _resolve_citation_page_map(plan, lookup)
            lines.extend(["", "## Danh mục nguồn SGK", ""])
            for cid in source_ids:
                _, location, page = _describe_source_chunk(cid, lookup, citation_pages)
                lines.append(f"- `{cid}` — {location} ({page})")

    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Safe LaTeX -> Rich Text Math Formatting (DOCX & PDF only; Markdown stays raw)
# ---------------------------------------------------------------------------

_RICH_MATH_DELIM_RE = re.compile(
    r"(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|(?<!\\)\$(?!\s)(?:\\.|[^$\\\n])+?(?<!\s)\$)"
)
_BARE_COMB_MATH_RE = re.compile(
    r"(?<![A-Za-z0-9_])([CAP]_(\{[^{}]+\}|[0-9n])\^(\{[^{}]+\}|[0-9k])|P_(\{[^{}]+\}|[0-9]+|n))(?![A-Za-z0-9_])"
)
# Models often forget the $ around math, so powers such as x^2 and commands such as \exists appear in plain text.
_BARE_POWER_RE = re.compile(r"(?<=[A-Za-z0-9)])\^(?:\{([^{}]+)\}|([+-]?\d+|[nk](?![A-Za-z0-9])))")
_BARE_COMMAND_RE = re.compile(r"\\[A-Za-z]{2,}")
_LATEX_SYMBOL_MAP: tuple[tuple[str, str], ...] = (
    (r"\mathbb{R}", "ℝ"),
    (r"\mathbb{N}", "ℕ"),
    (r"\mathbb{Z}", "ℤ"),
    (r"\mathbb{Q}", "ℚ"),
    (r"\Leftrightarrow", "⇔"),
    (r"\Rightarrow", "⇒"),
    (r"\leftrightarrow", "↔"),
    (r"\rightarrow", "→"),
    (r"\subseteq", "⊆"),
    (r"\setminus", "\\"),
    (r"\approx", "≈"),
    (r"\forall", "∀"),
    (r"\exists", "∃"),
    (r"\notin", "∉"),
    (r"\subset", "⊂"),
    (r"\Delta", "Δ"),
    (r"\Omega", "Ω"),
    (r"\infty", "∞"),
    (r"\times", "×"),
    (r"\cdot", "·"),
    (r"\leq", "≤"),
    (r"\geq", "≥"),
    (r"\neq", "≠"),
    (r"\cup", "∪"),
    (r"\cap", "∩"),
    (r"\le", "≤"),
    (r"\ge", "≥"),
    (r"\ne", "≠"),
    (r"\pm", "±"),
    (r"\pi", "π"),
    (r"\varnothing", "∅"),
    (r"\emptyset", "∅"),
    (r"\complement", "∁"),
    (r"\supset", "⊃"),
    (r"\supseteq", "⊇"),
    (r"\mapsto", "↦"),
    (r"\iff", "⇔"),
    (r"\implies", "⇒"),
    (r"\ldots", "…"),
    (r"\cdots", "⋯"),
    (r"\dots", "…"),
    (r"\lbrace", "{"),
    (r"\rbrace", "}"),
    (r"\mid", "|"),
    (r"\nmid", "∤"),
    (r"\neg", "¬"),
    (r"\lnot", "¬"),
    (r"\land", "∧"),
    (r"\wedge", "∧"),
    (r"\lor", "∨"),
    (r"\vee", "∨"),
    (r"\equiv", "≡"),
    (r"\alpha", "α"),
    (r"\beta", "β"),
    (r"\degree", "°"),
    (r"\circ", "∘"),
    (r"\div", "÷"),
    (r"\sum", "∑"),
    (r"\in", "∈"),
    (r"\to", "→"),
)
_LATEX_NOISE_RE = re.compile(r"\\(?:left|right|[Bb]igg?[lr]?)(?![A-Za-z])")
_LATEX_SPACING_RE = re.compile(r"\\(?:quad|qquad|,|;|!)")
_BRACED_CMD_RE = re.compile(r"\\(?:text|mathrm|textbf|operatorname)\{([^{}]*)\}")
_OVERLINE_RE = re.compile(r"\\(?:overline|bar)\{([^{}]*)\}")
_CASES_RE = re.compile(r"\\begin\{(cases|aligned|array)\}(?:\{[^{}]*\})?([\s\S]*?)\\end\{\1\}")
_BINOM_RE = re.compile(r"\\[dt]?binom\{([^{}]*)\}\{([^{}]*)\}")


def _flatten_cases(match: re.Match[str]) -> str:
    """Write a system on one line, "{ a; b", because DOCX/PDF text runs cannot stack rows."""
    rows = [re.sub(r"\s*&\s*", " ", row).strip() for row in re.split(r"\\\\", match.group(2))]
    body = "; ".join(row for row in rows if row)
    return r"\{ " + body if match.group(1) == "cases" else body


def _read_braced_group(src: str, pos: int) -> tuple[str, int] | None:
    if pos >= len(src) or src[pos] != "{":
        return None
    depth = 0
    start = pos + 1
    for i in range(pos, len(src)):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                return src[start:i], i + 1
    return None


def _replace_frac_and_sqrt(expr: str) -> str:
    out: list[str] = []
    i = 0
    n = len(expr)
    while i < n:
        matched_frac = False
        for cmd in (r"\dfrac", r"\tfrac", r"\frac"):
            if expr.startswith(cmd, i):
                j = i + len(cmd)
                while j < n and expr[j].isspace():
                    j += 1
                num_g = _read_braced_group(expr, j)
                if num_g is not None:
                    num, j2 = num_g
                    while j2 < n and expr[j2].isspace():
                        j2 += 1
                    den_g = _read_braced_group(expr, j2)
                    if den_g is not None:
                        den, j3 = den_g
                        num_s = _replace_frac_and_sqrt(num).strip()
                        den_s = _replace_frac_and_sqrt(den).strip()
                        if any(ch in num_s for ch in "+-*/ "):
                            num_s = f"({num_s})"
                        if any(ch in den_s for ch in "+-*/ ()"):
                            den_s = f"({den_s})"
                        out.append(f"{num_s}/{den_s}")
                        i = j3
                        matched_frac = True
                        break
                    elif j2 < n and expr[j2].isalnum():
                        num_s = _replace_frac_and_sqrt(num).strip()
                        den_s = expr[j2]
                        out.append(f"{num_s}/{den_s}")
                        i = j2 + 1
                        matched_frac = True
                        break
                elif j + 1 < n and expr[j].isdigit() and expr[j + 1].isdigit():
                    out.append(f"{expr[j]}/{expr[j + 1]}")
                    i = j + 2
                    matched_frac = True
                    break
        if matched_frac:
            continue
        if expr.startswith(r"\sqrt", i):
            j = i + len(r"\sqrt")
            while j < n and expr[j].isspace():
                j += 1
            root_deg = ""
            if j < n and expr[j] == "[":
                end_b = expr.find("]", j + 1)
                if end_b != -1:
                    root_deg = expr[j + 1 : end_b].strip()
                    j = end_b + 1
                    while j < n and expr[j].isspace():
                        j += 1
            grp = _read_braced_group(expr, j)
            if grp is not None:
                inner, j2 = grp
                inner_s = _replace_frac_and_sqrt(inner).strip()
                prefix = "∛" if root_deg == "3" else (f"({root_deg})√" if root_deg else "√")
                out.append(f"{prefix}{inner_s}" if len(inner_s) == 1 else f"{prefix}({inner_s})")
                i = j2
                continue
        out.append(expr[i])
        i += 1
    return "".join(out)


def _normalize_latex_expr(expr: str) -> str:
    cleaned = expr.strip()
    cleaned = replace_paren_sqrt_to_latex(cleaned)
    # Restore LaTeX commands whose leading backslash was dropped by an LLM (e.g. "$sqrt{x}$", "$frac{1}{2}$").
    cleaned = re.sub(
        r"(?<!\\)\b(sqrt(?=\s*[\[{])|(?:d|t)?frac(?=\s*\{)|(?:overline|bar|mathbb|binom)(?=\s*\{))",
        r"\\\1",
        cleaned,
    )
    cleaned = re.sub(r"(?<!\\)\bDelta\b", "Δ", cleaned)
    cleaned = re.sub(r"(?<!\\)\bOmega\b", "Ω", cleaned)
    cleaned = cleaned.replace("½", "1/2").replace("¼", "1/4").replace("¾", "3/4")
    cleaned = _CASES_RE.sub(_flatten_cases, cleaned)
    cleaned = _BINOM_RE.sub(r"C_{\1}^{\2}", cleaned)
    cleaned = _replace_frac_and_sqrt(cleaned)
    cleaned = _BRACED_CMD_RE.sub(r"\1", cleaned)
    cleaned = _OVERLINE_RE.sub(lambda m: m.group(1) + "\u0304", cleaned)
    cleaned = _LATEX_NOISE_RE.sub("", cleaned)
    cleaned = _LATEX_SPACING_RE.sub(" ", cleaned)
    for src, target in _LATEX_SYMBOL_MAP:
        cleaned = re.sub(re.escape(src) + r"(?![A-Za-z])", lambda _m, t=target: t, cleaned)
    cleaned = cleaned.replace(r"\%", "%").replace(r"\{", "{").replace(r"\}", "}")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _parse_scripts_to_segments(expr: str) -> list[tuple[str, str]]:
    segs: list[tuple[str, str]] = []
    i = 0
    n = len(expr)

    def push(kind: str, val: str) -> None:
        if not val:
            return
        if segs and segs[-1][0] == kind:
            segs[-1] = (kind, segs[-1][1] + val)
        else:
            segs.append((kind, val))

    while i < n:
        ch = expr[i]
        if ch in ("^", "_") and i + 1 < n:
            kind = "sup" if ch == "^" else "sub"
            grp = _read_braced_group(expr, i + 1)
            if grp is not None:
                inner, j = grp
                push(kind, _normalize_latex_expr(inner))
                i = j
                continue
            j = i + 1
            if expr[j] in ("+", "-") and j + 1 < n and expr[j + 1].isalnum():
                push(kind, expr[j : j + 2])
                i = j + 2
                continue
            if expr[j].isalnum():
                push(kind, expr[j])
                i = j + 1
                continue
        push("text", ch)
        i += 1
    return segs


def _tokenize_rich_math(text: str | None) -> list[tuple[str, str]]:
    """Convert delimited LaTeX and bare C_n^k/A_n^k/P_n into (kind, content) segments."""
    if not text:
        return []
    raw = str(text)
    segs: list[tuple[str, str]] = []

    def push(kind: str, val: str) -> None:
        if not val:
            return
        if segs and segs[-1][0] == kind:
            segs[-1] = (kind, segs[-1][1] + val)
        else:
            segs.append((kind, val))

    def emit_powers(chunk: str) -> None:
        p = 0
        for bm in _BARE_POWER_RE.finditer(chunk):
            push("text", chunk[p : bm.start()])
            push("sup", bm.group(1) or bm.group(2))
            p = bm.end()
        push("text", chunk[p:])

    def emit_plain(chunk: str) -> None:
        if "sqrt" in chunk or "frac" in chunk:
            chunk = replace_paren_sqrt_to_latex(chunk)
            chunk = re.sub(
                r"(?<!\\)\b(sqrt(?=\s*[\[{])|(?:d|t)?frac(?=\s*\{))",
                r"\\\1",
                chunk,
            )
        if _BARE_COMMAND_RE.search(chunk):
            stripped = chunk.strip()
            start = chunk.index(stripped)
            chunk = chunk[:start] + _normalize_latex_expr(stripped) + chunk[start + len(stripped):]
        p = 0
        for bm in _BARE_COMB_MATH_RE.finditer(chunk):
            emit_powers(chunk[p : bm.start()])
            for k, v in _parse_scripts_to_segments(bm.group(0)):
                push(k, v)
            p = bm.end()
        emit_powers(chunk[p:])

    last = 0
    for m in _RICH_MATH_DELIM_RE.finditer(raw):
        if m.start() > last:
            emit_plain(raw[last : m.start()])
        token = m.group(0)
        if (token.startswith("$$") and token.endswith("$$")) or (token.startswith(r"\[") and token.endswith(r"\]")):
            inner = token[2:-2]
        elif token.startswith(r"\(") and token.endswith(r"\)"):
            inner = token[2:-2]
        else:
            inner = token[1:-1]
        for k, v in _parse_scripts_to_segments(_normalize_latex_expr(inner)):
            push(k, v)
        last = m.end()
    if last < len(raw):
        emit_plain(raw[last:])
    return segs


_BARE_COMPOUND_START_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?P<cmd>\\?sqrt(?:\s*\[[^\[\]]+\])?|\\?(?:d|t)?frac)\s*(?P<opener>[\(\{])"
)


def _read_paren_group(src: str, pos: int) -> tuple[str, int] | None:
    if pos >= len(src) or src[pos] != "(":
        return None
    depth = 0
    start = pos + 1
    for i in range(pos, len(src)):
        if src[i] == "(":
            depth += 1
        elif src[i] == ")":
            depth -= 1
            if depth == 0:
                return src[start:i], i + 1
    return None


def _split_plain_with_bare_compound_math(chunk: str) -> list[tuple[str, str]]:
    """Promote bare sqrt(...), sqrt{...}, and frac{...}{...} outside $...$ into inline_math."""
    if not chunk or ("sqrt" not in chunk and "frac" not in chunk):
        return [("text", chunk)] if chunk else []
    parts: list[tuple[str, str]] = []
    pos = 0
    n = len(chunk)
    while pos < n:
        match = _BARE_COMPOUND_START_RE.search(chunk, pos)
        if not match:
            parts.append(("text", chunk[pos:]))
            break
        raw_cmd = match.group("cmd")
        opener = match.group("opener")
        opener_idx = match.end() - 1
        norm_cmd = raw_cmd if raw_cmd.startswith("\\") else f"\\{raw_cmd}"

        if "sqrt" in norm_cmd:
            grp = (
                _read_paren_group(chunk, opener_idx)
                if opener == "("
                else _read_braced_group(chunk, opener_idx)
            )
            if grp is None:
                parts.append(("text", chunk[pos : match.end()]))
                pos = match.end()
                continue
            inner, end_idx = grp
            if match.start() > pos:
                parts.append(("text", chunk[pos : match.start()]))
            parts.append(("inline_math", f"{norm_cmd}{{{replace_paren_sqrt_to_latex(inner)}}}"))
            pos = end_idx
            continue

        # frac / dfrac / tfrac requires two braced groups
        if opener != "{":
            parts.append(("text", chunk[pos : match.end()]))
            pos = match.end()
            continue
        num_g = _read_braced_group(chunk, opener_idx)
        if num_g is None:
            parts.append(("text", chunk[pos : match.end()]))
            pos = match.end()
            continue
        num, j2 = num_g
        while j2 < n and chunk[j2].isspace():
            j2 += 1
        den_g = _read_braced_group(chunk, j2)
        if den_g is None:
            parts.append(("text", chunk[pos : match.end()]))
            pos = match.end()
            continue
        den, end_idx = den_g
        if match.start() > pos:
            parts.append(("text", chunk[pos : match.start()]))
        parts.append(
            (
                "inline_math",
                f"{norm_cmd}{{{replace_paren_sqrt_to_latex(num)}}}{{{replace_paren_sqrt_to_latex(den)}}}",
            )
        )
        pos = end_idx
    return parts


def _split_text_and_math(line: str) -> list[tuple[str, str]]:
    """Split a single line into ('text', chunk), ('inline_math', tex), ('display_math', tex)."""
    if not line:
        return []
    parts: list[tuple[str, str]] = []
    last = 0
    for m in _RICH_MATH_DELIM_RE.finditer(line):
        if m.start() > last:
            parts.extend(_split_plain_with_bare_compound_math(line[last : m.start()]))
        token = m.group(0)
        if (token.startswith("$$") and token.endswith("$$")) or (
            token.startswith(r"\[") and token.endswith(r"\]")
        ):
            parts.append(("display_math", token[2:-2]))
        elif token.startswith(r"\(") and token.endswith(r"\)"):
            parts.append(("inline_math", token[2:-2]))
        else:
            parts.append(("inline_math", token[1:-1]))
        last = m.end()
    if last < len(line):
        parts.extend(_split_plain_with_bare_compound_math(line[last:]))
    return parts


def _add_rich_text_fallback_runs(
    paragraph,
    text: str | None,
    *,
    bold: bool = False,
    italic: bool = False,
) -> None:
    """Append python-docx runs with Unicode math symbols and superscript/subscript."""
    if not text:
        return
    for kind, content in _tokenize_rich_math(text):
        run = paragraph.add_run(content)
        if bold:
            run.bold = True
        if italic:
            run.italic = True
        if kind == "sup":
            run.font.superscript = True
        elif kind == "sub":
            run.font.subscript = True


def _add_rich_runs(paragraph, text: str | None, *, bold: bool = False, italic: bool = False) -> None:
    """Append python-docx runs, compiling delimited LaTeX to native Word OMML (<m:oMath>)."""
    if not text:
        return
    raw_lines = str(text).split("\n")
    for line_idx, raw_line in enumerate(raw_lines):
        if line_idx > 0:
            paragraph.add_run().add_break()
        parts = _split_text_and_math(raw_line)
        non_empty_parts = [(k, v) for k, v in parts if v.strip()]
        is_standalone_display = (
            len(non_empty_parts) == 1 and non_empty_parts[0][0] == "display_math"
        )
        for kind, content in parts:
            if kind == "text":
                _add_rich_text_fallback_runs(paragraph, content, bold=bold, italic=italic)
                continue
            omml_el = latex_to_omml_element(
                content,
                display=is_standalone_display,
                bold=bold,
                italic=italic,
            )
            if omml_el is not None:
                paragraph._p.append(omml_el)
            else:
                _add_rich_text_fallback_runs(paragraph, f"${content}$", bold=bold, italic=italic)


# ---------------------------------------------------------------------------
# DOCX Styling Helpers & Exporter (P0 — Teacher Edition & Student Worksheet)
# ---------------------------------------------------------------------------


def _set_cell_shading(cell, fill_hex: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill_hex)
    tc_pr.append(shd)


def _set_table_borders(table, color_hex: str = "B8C4D4") -> None:
    tbl_pr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        element = OxmlElement(f"w:{edge}")
        element.set(qn("w:val"), "single")
        element.set(qn("w:sz"), "4")
        element.set(qn("w:space"), "0")
        element.set(qn("w:color"), color_hex)
        borders.append(element)
    tbl_pr.append(borders)


def _configure_document_styles(doc: Document) -> None:
    for section in doc.sections:
        section.top_margin = Cm(2.0)
        section.bottom_margin = Cm(2.0)
        section.left_margin = Cm(2.2)
        section.right_margin = Cm(2.0)

    normal = doc.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(12)
    rpr = normal.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        rfonts.set(qn(attr), "Times New Roman")

    for style_name, size_pt, color_rgb in (
        ("Heading 1", 16, RGBColor(0x1B, 0x36, 0x5D)),
        ("Heading 2", 13.5, RGBColor(0x1F, 0x4E, 0x79)),
        ("Heading 3", 12, RGBColor(0x2E, 0x5B, 0x88)),
    ):
        if style_name in doc.styles:
            style = doc.styles[style_name]
            style.font.name = "Times New Roman"
            style.font.size = Pt(size_pt)
            style.font.bold = True
            style.font.color.rgb = color_rgb


def _add_banner_box(doc: Document, title: str, lines: Sequence[str], *, fill_hex: str) -> None:
    table = doc.add_table(rows=1, cols=1)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    _set_table_borders(table, color_hex="D99B26" if fill_hex == "FFF4E5" else "7EA6D8")
    cell = table.cell(0, 0)
    _set_cell_shading(cell, fill_hex)
    p = cell.paragraphs[0]
    run = p.add_run(title)
    run.bold = True
    for line in lines:
        lp = cell.add_paragraph()
        _add_rich_runs(lp, f"• {line}")
        lp.paragraph_format.space_before = Pt(2)
        lp.paragraph_format.space_after = Pt(2)


def _add_plot_images(
    doc: Document,
    plot_images: Sequence[Path | str | bytes | tuple[str, Path | str | bytes]] | None,
) -> None:
    if not plot_images:
        return
    doc.add_heading("Hình vẽ / Đồ thị minh họa", level=2)
    for idx, item in enumerate(plot_images, start=1):
        caption = f"Hình {idx}"
        source: Path | str | bytes
        if isinstance(item, tuple):
            caption, source = item
        else:
            source = item
        stream = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else str(source)
        p_img = doc.add_paragraph()
        p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_img.add_run().add_picture(stream, width=Inches(5.0))
        p_cap = doc.add_paragraph()
        p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _add_rich_runs(p_cap, caption, italic=True)


def _plot_dedup_key(spec: MathVerificationSpec) -> str:
    if isinstance(spec, (QuadraticVertexSpec, QuadraticRootsSpec)):
        coeffs = tuple(str(_parse_rational(v)) for v in (spec.a, spec.b, spec.c))
        return f"quadratic:{coeffs}"
    return spec.model_dump_json()


def render_plan_plot_images(plan: LessonPlan) -> list[tuple[str, bytes]]:
    """Render deduplicated PNG charts from verified plottable TierTask specs."""
    rendered: list[tuple[str, bytes]] = []
    seen_keys: set[str] = set()

    for activity in plan.activities:
        for task in activity.tiers:
            spec = task.verification
            if spec is None or not isinstance(spec, _PLOTTABLE_SPEC_TYPES):
                continue
            dedup_key = _plot_dedup_key(spec)
            if dedup_key in seen_keys:
                continue
            try:
                png_bytes = render_plot(spec)
            except Exception as exc:
                logger.warning(
                    "Skipping plot for %s/%s (%s): %s",
                    activity.id,
                    task.tier,
                    getattr(spec, "problem_type", type(spec).__name__),
                    exc,
                )
                continue
            seen_keys.add(dedup_key)
            code, label = TIER_LABELS.get(task.tier, (task.tier.upper(), task.tier))
            chart_title = _PLOT_TYPE_LABELS.get(spec.problem_type, "Đồ thị minh họa")
            caption = f"{chart_title} — Mức {code} ({label}) · {activity.title}"
            rendered.append((caption, png_bytes))

    return rendered


def _add_tier_worksheet_page(
    doc: Document,
    plan: LessonPlan,
    tier: TierName,
    items: Sequence[tuple[Activity, TierTask]],
    *,
    add_page_break_before: bool,
    for_student: bool,
    source_display: str | None = None,
) -> None:
    if add_page_break_before:
        doc.add_page_break()

    code, label = TIER_LABELS[tier]
    header = doc.add_heading(f"PHIẾU HỌC TẬP — MỨC {code} ({label.upper()})", level=1)
    header.alignment = WD_ALIGN_PARAGRAPH.CENTER

    clean_title = _clean_display_title(plan.title)
    sub = doc.add_paragraph(f"Bài học: {clean_title} · {source_display or _resolve_source_display(plan)}")
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER

    if for_student:
        info = doc.add_paragraph(
            "Họ và tên học sinh: ....................................................   Lớp: ..............."
        )
        info.paragraph_format.space_after = Pt(8)

    if plan.shared_core_task:
        core_p = doc.add_paragraph()
        core_run = core_p.add_run("Nhiệm vụ trọng tâm chung: ")
        core_run.bold = True
        _add_rich_runs(core_p, plan.shared_core_task)

    for idx, (activity, task) in enumerate(items, start=1):
        h3 = doc.add_heading("", level=3)
        _add_rich_runs(h3, f"Nhiệm vụ {idx}: {activity.title}")

        p_bloom = doc.add_paragraph()
        p_bloom.add_run("Mức độ nhận thức (Thang đo Bloom): ").bold = True
        p_bloom.add_run(format_bloom_badge(resolve_tier_bloom(task))).italic = True

        if activity.shared_core and activity.shared_core != plan.shared_core_task:
            p_sc = doc.add_paragraph()
            r_sc = p_sc.add_run("Yêu cầu chung của lớp: ")
            r_sc.bold = True
            _add_rich_runs(p_sc, activity.shared_core)

        p_task = doc.add_paragraph()
        r_task = p_task.add_run("Đề bài: ")
        r_task.bold = True
        _add_rich_runs(p_task, task.task)

        if task.hints:
            p_h = doc.add_paragraph()
            p_h.add_run("Gợi ý thực hiện:").bold = True
            for hint in task.hints:
                _add_rich_runs(doc.add_paragraph(style="List Bullet"), hint)

        if for_student:
            p_work = doc.add_paragraph()
            p_work.add_run("Phần trình bày bài làm của học sinh:").bold = True
            for _ in range(4):
                doc.add_paragraph("....................................................................................................................................")
        elif task.expected_product:
            p_prod = doc.add_paragraph()
            p_prod.add_run("Sản phẩm dự kiến: ").bold = True
            _add_rich_runs(p_prod, task.expected_product)


def _add_exit_ticket_docx_page(
    doc: Document,
    plan: LessonPlan,
    *,
    for_student: bool,
    source_display: str | None = None,
) -> None:
    if not plan.exit_ticket:
        return
    doc.add_page_break()
    header = doc.add_heading("PHIẾU KIỂM TRA NHANH CUỐI GIỜ (EXIT TICKET)", level=1)
    header.alignment = WD_ALIGN_PARAGRAPH.CENTER

    clean_title = _clean_display_title(plan.title)
    sub = doc.add_paragraph(
        f"Bài học: {clean_title} · {source_display or _resolve_source_display(plan)} · Thời gian: 3–5 phút"
    )
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER

    if for_student:
        info = doc.add_paragraph(
            "Họ và tên học sinh: ....................................................   Lớp: ..............."
        )
        info.paragraph_format.space_after = Pt(8)

    for idx, item in enumerate(plan.exit_ticket, start=1):
        p_q = doc.add_paragraph()
        p_q.paragraph_format.space_before = Pt(6)
        _add_rich_runs(
            p_q,
            f"{item.id or f'ET{idx}'} [{format_bloom_badge(item.bloom_level)}]: ",
            bold=True,
        )
        _add_rich_runs(p_q, item.question)
        for opt in item.options:
            _add_rich_runs(doc.add_paragraph(style="List Bullet"), opt)
        if for_student:
            doc.add_paragraph("Câu trả lời / lựa chọn của em: ............................................................")


def _add_bloom_matrix_and_rubric_docx(doc: Document, plan: LessonPlan) -> None:
    matrix_rows = build_bloom_matrix(plan)
    if matrix_rows:
        doc.add_paragraph().add_run("4. Ma trận mục tiêu × Thang đo Bloom (2001):").bold = True
        tbl = doc.add_table(rows=1, cols=5)
        tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        _set_table_borders(tbl)
        headers = ("Mục tiêu", "Mức nhận thức", "Bậc Bloom", "Hoạt động / Tầng", "Tiêu chí đạt")
        for col_idx, text in enumerate(headers):
            cell = tbl.rows[0].cells[col_idx]
            _set_cell_shading(cell, "D9E2F3")
            cell.paragraphs[0].add_run(text).bold = True
        for row in matrix_rows:
            cells = tbl.add_row().cells
            _add_rich_runs(cells[0].paragraphs[0], row["objective"])
            cells[1].paragraphs[0].text = row["moet_level"]
            cells[2].paragraphs[0].text = row["bloom_label"]
            cells[3].paragraphs[0].text = row["activities_or_tiers"]
            cells[4].paragraphs[0].text = row["assessment_criteria"]
        doc.add_paragraph().add_run(BLOOM_MOET_NOTE).italic = True


def _add_bloom_rubric_docx(doc: Document, plan: LessonPlan) -> None:
    rubric_rows = build_bloom_rubric(plan)
    if not rubric_rows:
        return
    doc.add_heading("Rubric đánh giá nhanh theo 3 mức", level=2)
    tbl = doc.add_table(rows=1, cols=4)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    _set_table_borders(tbl)
    for col_idx, text in enumerate(("Mức độ", "Bậc Bloom", "Tiêu chí đánh giá", "Định hướng tiếp theo")):
        cell = tbl.rows[0].cells[col_idx]
        _set_cell_shading(cell, "D9E2F3")
        cell.paragraphs[0].add_run(text).bold = True
    for row in rubric_rows:
        cells = tbl.add_row().cells
        cells[0].paragraphs[0].add_run(row["level"]).bold = True
        cells[1].paragraphs[0].text = row["bloom_range"]
        cells[2].paragraphs[0].text = row["criteria"]
        cells[3].paragraphs[0].text = row["next_step"]


def _add_fallback_worksheet_pages(
    doc: Document,
    plan: LessonPlan,
    *,
    add_page_break_before: bool,
    for_student: bool,
) -> None:
    if not plan.worksheet:
        return
    for idx, entry in enumerate(plan.worksheet):
        if add_page_break_before or idx > 0:
            doc.add_page_break()
        if idx < len(TIER_ORDER):
            code, label = TIER_LABELS[TIER_ORDER[idx]]
            title = f"PHIẾU HỌC TẬP — MỨC {code} ({label.upper()})"
        else:
            title = f"PHIẾU HỌC TẬP — PHẦN {idx + 1}"

        header = doc.add_heading(title, level=1)
        header.alignment = WD_ALIGN_PARAGRAPH.CENTER
        sub = doc.add_paragraph(f"Bài học: {plan.title} · {plan.source}")
        sub.alignment = WD_ALIGN_PARAGRAPH.CENTER

        if for_student:
            doc.add_paragraph(
                "Họ và tên học sinh: ....................................................   Lớp: ..............."
            )
        _add_rich_runs(doc.add_paragraph(), entry)
        if for_student:
            doc.add_paragraph("Phần trình bày bài làm của học sinh:").runs[0].bold = True
            for _ in range(4):
                doc.add_paragraph("....................................................................................................................................")


def export_docx(
    plan: LessonPlan,
    *,
    include_answers: bool = True,
    chunk_lookup: Mapping[str, TextbookChunk] | None = None,
    plot_images: Sequence[Path | str | bytes | tuple[str, Path | str | bytes]] | None = None,
    auto_render_plots: bool = True,
) -> bytes:
    """Export ``LessonPlan`` to a DOCX byte buffer (Teacher Edition or Student Worksheet)."""
    if not include_answers:
        plan = student_safe_plan(plan)
    doc = Document()
    _configure_document_styles(doc)

    lookup = chunk_lookup if chunk_lookup is not None else load_chunk_lookup()
    grouped_tiers = _collect_tiered_tasks(plan)
    has_tiers = _has_structured_tiers(grouped_tiers)

    if plot_images is not None:
        resolved_plots = plot_images
    elif include_answers and auto_render_plots:
        resolved_plots = render_plan_plot_images(plan)
    else:
        resolved_plots = None

    if not include_answers:
        # Student Worksheet Edition: ONLY differentiated worksheets (zero teacher answers/notes)
        if has_tiers:
            first_page = True
            for tier in TIER_ORDER:
                items = grouped_tiers[tier]
                if not items:
                    continue
                _add_tier_worksheet_page(
                    doc,
                    plan,
                    tier,
                    items,
                    add_page_break_before=not first_page,
                    for_student=True,
                )
                first_page = False
        else:
            _add_fallback_worksheet_pages(
                doc,
                plan,
                add_page_break_before=False,
                for_student=True,
            )
        if plan.exit_ticket:
            _add_exit_ticket_docx_page(doc, plan, for_student=True)
        _add_plot_images(doc, resolved_plots)
        buffer = io.BytesIO()
        doc.save(buffer)
        return buffer.getvalue()

    # Teacher Edition (MOET Công văn 5512/BGDĐT-GDTrH):
    # Header + Review Banner + I. Mục tiêu + II. Thiết bị/Hồ sơ + III. Tiến trình + IV. Live Pivot + Plots + 3-Tier Worksheets + Answer Key + Citations
    clean_title = _clean_display_title(plan.title)
    source_display = _resolve_source_display(plan, lookup)

    title_h = doc.add_heading(f"KẾ HOẠCH BÀI DẠY: {clean_title.upper()}", level=1)
    title_h.alignment = WD_ALIGN_PARAGRAPH.CENTER

    subj_p = doc.add_paragraph("Môn học: Toán học · Lớp: 10 · Bộ sách: Kết nối tri thức với cuộc sống")
    subj_p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    meta_p = doc.add_paragraph(
        f"{source_display}  |  Thời lượng: {plan.profile.duration_min} phút  |  Phiên bản v{plan.version}"
    )
    meta_p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    status_label = REVIEW_STATUS_LABELS.get(plan.review_status, plan.review_status)
    is_clean = plan.review_status == "VERIFIED" and not plan.warnings
    _add_banner_box(
        doc,
        f"TRẠNG THÁI KIỂM CHỨNG: {status_label}",
        _status_banner_lines(plan),
        fill_hex="EDF4FC" if is_clean else "FFF4E5",
    )

    # I. Objectives (5512: Kiến thức / Năng lực / Phẩm chất)
    doc.add_heading("I. MỤC TIÊU", level=2)
    doc.add_paragraph().add_run("1. Về kiến thức:").bold = True
    for objective in plan.objectives:
        _add_rich_runs(doc.add_paragraph(style="List Bullet"), objective)
    if plan.shared_core_task:
        p_sc = doc.add_paragraph()
        p_sc.add_run("Nhiệm vụ trọng tâm chung (Shared Core): ").bold = True
        _add_rich_runs(p_sc, plan.shared_core_task)

    doc.add_paragraph().add_run("2. Về năng lực:").bold = True
    doc.add_paragraph(
        "Năng lực toán học: tư duy và lập luận toán học, mô hình hóa toán học, giải quyết vấn đề và giao tiếp toán học theo mức phân hóa.",
        style="List Bullet",
    )
    doc.add_paragraph(
        "Năng lực chung: tự chủ và tự học, giao tiếp và hợp tác nhóm theo nhiệm vụ phiếu học tập.",
        style="List Bullet",
    )

    doc.add_paragraph().add_run("3. Về phẩm chất:").bold = True
    doc.add_paragraph(
        "Chăm chỉ (tự giác thực hiện nhiệm vụ), trung thực (kiểm tra và báo cáo đúng kết quả), trách nhiệm (hợp tác tích cực trong nhóm).",
        style="List Bullet",
    )
    _add_bloom_matrix_and_rubric_docx(doc, plan)

    # II. Equipment, materials & class profile
    doc.add_heading("II. THIẾT BỊ DẠY HỌC, HỌC LIỆU VÀ HỒ SƠ LỚP HỌC", level=2)
    equipment_txt = ", ".join(plan.profile.effective_equipment) if plan.profile.effective_equipment else "Bảng lớp"
    profile_rows = [
        ("Đối với Giáo viên", f"KHBD, SGK Toán 10 KNTT, {equipment_txt}, phiếu học tập 3 mức A/B/C."),
        ("Đối với Học sinh", "SGK Toán 10 KNTT, vở ghi, dụng cụ học tập, máy tính cầm tay."),
        ("Thời lượng tiết học", f"{plan.profile.duration_min} phút (đệm {plan.buffer_min} phút)"),
        ("Sĩ số lớp", f"{plan.profile.class_size} học sinh"),
        (
            "Phân hóa 3 nhóm",
            f"A — Hỗ trợ: {plan.profile.support_pct}% | B — Tiêu chuẩn: {plan.profile.standard_pct}% | C — Mở rộng: {plan.profile.extension_pct}%",
        ),
        (
            "Lỗ hổng kiến thức cần ôn",
            ", ".join(plan.profile.effective_learning_gaps) if plan.profile.effective_learning_gaps else "Không có",
        ),
    ]
    prof_table = doc.add_table(rows=len(profile_rows), cols=2)
    prof_table.alignment = WD_TABLE_ALIGNMENT.CENTER
    _set_table_borders(prof_table)
    for row_idx, (k, v) in enumerate(profile_rows):
        left_cell, right_cell = prof_table.rows[row_idx].cells
        _set_cell_shading(left_cell, "F2F6FA")
        left_cell.paragraphs[0].add_run(k).bold = True
        right_cell.paragraphs[0].text = v

    # III. Progress table (5512 4-step cues) starts cleanly on a new page with its header
    doc.add_page_break()
    doc.add_heading("III. TIẾN TRÌNH DẠY HỌC", level=2)
    prog_table = doc.add_table(rows=1, cols=4)
    prog_table.alignment = WD_TABLE_ALIGNMENT.CENTER
    _set_table_borders(prog_table)
    headers = (
        "Hoạt động & Thời gian",
        "Hoạt động của Giáo viên (Chuyển giao & Kết luận)",
        "Hoạt động của Học sinh (Thực hiện & Báo cáo)",
        "Sản phẩm dự kiến",
    )
    for col_idx, text in enumerate(headers):
        cell = prog_table.rows[0].cells[col_idx]
        _set_cell_shading(cell, "D9E2F3")
        run = cell.paragraphs[0].add_run(text)
        run.bold = True

    total_minutes = 0
    for act in plan.activities:
        total_minutes += act.minutes
        row_cells = prog_table.add_row().cells
        # Col 0: Phase, title, minutes, objectives/sources
        c0 = row_cells[0].paragraphs[0]
        c0.add_run(f"{act.phase}\n").bold = True
        _add_rich_runs(c0, f"{act.title}\n({act.minutes} phút)")
        if act.objective_ids:
            row_cells[0].add_paragraph(f"Mục tiêu: {', '.join(act.objective_ids)}")
        if act.source_chunk_ids:
            row_cells[0].add_paragraph(f"Nguồn: {', '.join(act.source_chunk_ids)}")

        # Col 1: Teacher action (fallback to description)
        _add_rich_runs(row_cells[1].paragraphs[0], act.teacher_action or act.description or "—")
        if act.teacher_action and act.description and act.description not in act.teacher_action:
            _add_rich_runs(row_cells[1].add_paragraph(), f"Mô tả chung: {act.description}")

        # Col 2: Student action
        _add_rich_runs(
            row_cells[2].paragraphs[0],
            act.student_action or "Thực hiện nhiệm vụ theo hướng dẫn của giáo viên.",
        )

        # Col 3: Expected product
        _add_rich_runs(
            row_cells[3].paragraphs[0],
            act.expected_product or "Hoàn thành bài làm / câu trả lời đúng trọng tâm.",
        )

    p_sum = doc.add_paragraph(
        f"Tổng thời lượng hoạt động: {total_minutes} phút + Đệm: {plan.buffer_min} phút "
        f"/ Ngân sách tiết học: {plan.profile.duration_min} phút."
    )
    if p_sum.runs:
        p_sum.runs[0].italic = True

    # Live Pivot rules
    if plan.pivot_rules:
        doc.add_heading("IV. PHƯƠNG ÁN ĐIỀU PHỐI LINH HOẠT (LIVE PIVOT)", level=2)
        for rule in plan.pivot_rules:
            _add_rich_runs(doc.add_paragraph(style="List Bullet"), rule)

    _add_bloom_rubric_docx(doc, plan)

    # Plot images on a fresh page so heading is never orphaned
    if resolved_plots:
        doc.add_page_break()
        _add_plot_images(doc, resolved_plots)

    # Differentiated 3-tier worksheets (each tier on its own page via page break)
    if has_tiers:
        for tier in TIER_ORDER:
            items = grouped_tiers[tier]
            if not items:
                continue
            _add_tier_worksheet_page(
                doc,
                plan,
                tier,
                items,
                add_page_break_before=True,
                for_student=False,
                source_display=source_display,
            )
    else:
        _add_fallback_worksheet_pages(
            doc,
            plan,
            add_page_break_before=True,
            for_student=False,
        )

    if plan.exit_ticket:
        _add_exit_ticket_docx_page(doc, plan, for_student=False, source_display=source_display)

    # Separate Teacher Answer Key page
    doc.add_page_break()
    ans_h = doc.add_heading("ĐÁP ÁN DÀNH CHO GIÁO VIÊN", level=1)
    ans_h.alignment = WD_ALIGN_PARAGRAPH.CENTER

    if plan.answer and not (has_tiers and _is_meta_placeholder_answer(plan.answer)):
        doc.add_heading("Đáp án trọng tâm chung", level=2)
        _add_rich_runs(doc.add_paragraph(), plan.answer)

    if has_tiers:
        for tier in TIER_ORDER:
            items = grouped_tiers[tier]
            if not items:
                continue
            code, label = TIER_LABELS[tier]
            doc.add_heading(f"Đáp án mức {code} — {label}", level=2)
            for idx, (act, task) in enumerate(items, start=1):
                p_ans = doc.add_paragraph()
                _add_rich_runs(p_ans, f"{idx}. [{act.title}] ", bold=True)
                _add_rich_runs(p_ans, task.answer)

    if plan.exit_ticket:
        doc.add_heading("Đáp án Phiếu kiểm tra nhanh (Exit Ticket)", level=2)
        for idx, item in enumerate(plan.exit_ticket, start=1):
            p_et = doc.add_paragraph()
            _add_rich_runs(p_et, f"{item.id or f'ET{idx}'} [{format_bloom_badge(item.bloom_level)}]: ", bold=True)
            _add_rich_runs(p_et, item.answer)

    # Source citations table (mapped from metadata)
    source_ids = _collect_source_chunk_ids(plan)
    if source_ids:
        citation_pages = _resolve_citation_page_map(plan, lookup)
        doc.add_heading("Danh mục nguồn trích dẫn SGK", level=2)
        src_table = doc.add_table(rows=1, cols=3)
        src_table.alignment = WD_TABLE_ALIGNMENT.CENTER
        _set_table_borders(src_table)
        for col_idx, text in enumerate(("Mã nguồn (chunk_id)", "Vị trí học liệu", "Trang in SGK")):
            cell = src_table.rows[0].cells[col_idx]
            _set_cell_shading(cell, "D9E2F3")
            cell.paragraphs[0].add_run(text).bold = True
        for cid in source_ids:
            cid_txt, loc_txt, page_txt = _describe_source_chunk(cid, lookup, citation_pages)
            row_cells = src_table.add_row().cells
            row_cells[0].paragraphs[0].text = cid_txt
            row_cells[1].paragraphs[0].text = loc_txt
            row_cells[2].paragraphs[0].text = page_txt

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# PDF Exporter (P1 — PyMuPDF Story with bundled DejaVuSans Vietnamese + Math)
# ---------------------------------------------------------------------------


def _html_esc(text: str | None) -> str:
    return html.escape(text or "", quote=True).replace("\n", "<br/>")


def _html_rich(text: str | None) -> str:
    parts: list[str] = []
    for kind, content in _tokenize_rich_math(text):
        escaped = _html_esc(content)
        if kind == "sup":
            parts.append(f"<sup>{escaped}</sup>")
        elif kind == "sub":
            parts.append(f"<sub>{escaped}</sub>")
        else:
            parts.append(escaped)
    return "".join(parts)


def _html_katex_rich(text: str | None) -> str:
    """Render delimited LaTeX as KaTeX spans with pre-rendered Unicode/sup/sub fallback."""
    if not text:
        return ""
    line_outputs: list[str] = []
    for raw_line in str(text).split("\n"):
        pieces: list[str] = []
        for kind, content in _split_text_and_math(raw_line):
            if kind == "text":
                pieces.append(_html_rich(content))
                continue
            tex = prepare_latex_for_typeset(content)
            fallback = _html_rich(f"${content}$")
            display_flag = "1" if kind == "display_math" else "0"
            cls = "katex-math katex-display-math" if kind == "display_math" else "katex-math"
            pieces.append(
                f'<span class="{cls}" data-tex="{html.escape(tex, quote=True)}" '
                f'data-display="{display_flag}">{fallback}</span>'
            )
        line_outputs.append("".join(pieces))
    return "<br/>".join(line_outputs)


def _resolve_plot_entries(
    plan: LessonPlan,
    *,
    include_answers: bool,
    plot_images: Sequence[Path | str | bytes | tuple[str, Path | str | bytes]] | None,
    auto_render_plots: bool,
) -> list[tuple[str, bytes]]:
    if plot_images is not None:
        resolved: list[tuple[str, bytes]] = []
        for idx, item in enumerate(plot_images, start=1):
            caption = f"Hình {idx}"
            src: Path | str | bytes
            if isinstance(item, tuple):
                caption, src = item
            else:
                src = item
            raw = bytes(src) if isinstance(src, (bytes, bytearray)) else Path(src).read_bytes()
            resolved.append((caption, raw))
        return resolved
    if include_answers and auto_render_plots:
        return render_plan_plot_images(plan)
    return []


def _build_pdf_tier_section(
    plan: LessonPlan,
    tier: TierName,
    items: Sequence[tuple[Activity, TierTask]],
    *,
    page_break: bool,
    for_student: bool,
    source_display: str | None = None,
    rich_fn: Callable[[str | None], str] = _html_rich,
) -> str:
    code, label = TIER_LABELS[tier]
    cls = ' class="pb"' if page_break else ""
    clean_title = _clean_display_title(plan.title)
    parts: list[str] = [
        f"<div{cls}>",
        f'<h1 class="center">PHIẾU HỌC TẬP — MỨC {_html_esc(code)} ({_html_esc(label.upper())})</h1>',
        f'<p class="center muted">Bài học: {_html_esc(clean_title)} · {_html_esc(source_display or _resolve_source_display(plan))}</p>',
    ]
    if for_student:
        parts.append(
            '<p class="student-line">Họ và tên học sinh: .................................................... &nbsp;&nbsp; Lớp: ...............</p>'
        )
    if plan.shared_core_task:
        parts.append(f'<p><b>Nhiệm vụ trọng tâm chung:</b> {rich_fn(plan.shared_core_task)}</p>')

    for idx, (activity, task) in enumerate(items, start=1):
        parts.append(f"<h3>Nhiệm vụ {idx}: {rich_fn(activity.title)}</h3>")
        parts.append(
            f'<p><b>Mức độ nhận thức (Thang đo Bloom):</b> <i>{_html_esc(format_bloom_badge(resolve_tier_bloom(task)))}</i></p>'
        )
        if activity.shared_core and activity.shared_core != plan.shared_core_task:
            parts.append(f'<p><b>Yêu cầu chung của lớp:</b> {rich_fn(activity.shared_core)}</p>')
        parts.append(f'<p><b>Đề bài:</b> {rich_fn(task.task)}</p>')
        if task.hints:
            parts.append("<p><b>Gợi ý thực hiện:</b></p><ul>")
            parts.extend(f"<li>{rich_fn(hint)}</li>" for hint in task.hints)
            parts.append("</ul>")
        if for_student:
            parts.append("<p><b>Phần trình bày bài làm của học sinh:</b></p>")
            parts.extend(
                '<p class="write-line">....................................................................................................................................</p>'
                for _ in range(4)
            )
        elif task.expected_product:
            parts.append(f'<p><b>Sản phẩm dự kiến:</b> {rich_fn(task.expected_product)}</p>')

    parts.append("</div>")
    return "\n".join(parts)


def _build_pdf_exit_ticket_section(
    plan: LessonPlan,
    *,
    for_student: bool,
    source_display: str | None = None,
    rich_fn: Callable[[str | None], str] = _html_rich,
) -> str:
    if not plan.exit_ticket:
        return ""
    clean_title = _clean_display_title(plan.title)
    parts: list[str] = [
        '<div class="pb">',
        '<h1 class="center">PHIẾU KIỂM TRA NHANH CUỐI GIỜ (EXIT TICKET)</h1>',
        f'<p class="center muted">Bài học: {_html_esc(clean_title)} · {_html_esc(source_display or _resolve_source_display(plan))} · Thời gian: 3–5 phút</p>',
    ]
    if for_student:
        parts.append(
            '<p class="student-line">Họ và tên học sinh: .................................................... &nbsp;&nbsp; Lớp: ...............</p>'
        )
    for idx, item in enumerate(plan.exit_ticket, start=1):
        parts.append(
            f'<p><b>{_html_esc(item.id or f"ET{idx}")} [{_html_esc(format_bloom_badge(item.bloom_level))}]:</b> {rich_fn(item.question)}</p>'
        )
        if item.options:
            parts.append("<ul>")
            parts.extend(f"<li>{rich_fn(opt)}</li>" for opt in item.options)
            parts.append("</ul>")
        if for_student:
            parts.append(
                '<p class="write-line">Câu trả lời / lựa chọn của em: ............................................................</p>'
            )
    parts.append("</div>")
    return "\n".join(parts)


def _build_pdf_html(
    plan: LessonPlan,
    *,
    include_answers: bool,
    lookup: Mapping[str, TextbookChunk],
    plot_entries: Sequence[tuple[str, bytes]],
    use_katex: bool = False,
    katex_dist_dir: Path | None = None,
) -> str:
    katex_mode = bool(use_katex and katex_dist_dir is not None)
    rich_fn: Callable[[str | None], str] = _html_katex_rich if katex_mode else _html_rich

    grouped_tiers = _collect_tiered_tasks(plan)
    has_tiers = _has_structured_tiers(grouped_tiers)

    clean_title = _clean_display_title(plan.title)
    source_display = _resolve_source_display(plan, lookup)

    body_parts: list[str] = []
    if not include_answers:
        # Strict Student Worksheet PDF: ONLY differentiated tasks & hints (0% answers / 0% solution plots)
        if has_tiers:
            first = True
            for tier in TIER_ORDER:
                items = grouped_tiers[tier]
                if not items:
                    continue
                body_parts.append(
                    _build_pdf_tier_section(
                        plan,
                        tier,
                        items,
                        page_break=not first,
                        for_student=True,
                        source_display=source_display,
                        rich_fn=rich_fn,
                    )
                )
                first = False
        else:
            for idx, entry in enumerate(plan.worksheet):
                cls = ' class="pb"' if idx > 0 else ""
                if idx < len(TIER_ORDER):
                    code, label = TIER_LABELS[TIER_ORDER[idx]]
                    heading = f"PHIẾU HỌC TẬP — MỨC {code} ({label.upper()})"
                else:
                    heading = f"PHIẾU HỌC TẬP — PHẦN {idx + 1}"
                body_parts.append(f"<div{cls}>")
                body_parts.append(f'<h1 class="center">{_html_esc(heading)}</h1>')
                body_parts.append(f'<p class="center muted">Bài học: {_html_esc(clean_title)} · {_html_esc(source_display)}</p>')
                body_parts.append(
                    '<p class="student-line">Họ và tên học sinh: .................................................... &nbsp;&nbsp; Lớp: ...............</p>'
                )
                body_parts.append(f"<p>{rich_fn(entry)}</p>")
                body_parts.append("<p><b>Phần trình bày bài làm của học sinh:</b></p>")
                body_parts.extend(
                    '<p class="write-line">....................................................................................................................................</p>'
                    for _ in range(4)
                )
                body_parts.append("</div>")
        if plan.exit_ticket:
            body_parts.append(
                _build_pdf_exit_ticket_section(
                    plan,
                    for_student=True,
                    source_display=source_display,
                    rich_fn=rich_fn,
                )
            )
    else:
        status_label = REVIEW_STATUS_LABELS.get(plan.review_status, plan.review_status)
        is_clean = plan.review_status == "VERIFIED" and not plan.warnings
        banner_cls = "banner ok" if is_clean else "banner warn"
        banner_lines = _status_banner_lines(plan)

        body_parts.append(f'<h1 class="center">KẾ HOẠCH BÀI DẠY: {_html_esc(clean_title.upper())}</h1>')
        body_parts.append(
            '<p class="center muted">Môn học: Toán học · Lớp: 10 · Bộ sách: Kết nối tri thức với cuộc sống</p>'
        )
        body_parts.append(
            f'<p class="center muted">{_html_esc(source_display)} &nbsp;|&nbsp; Thời lượng: {plan.profile.duration_min} phút &nbsp;|&nbsp; Phiên bản v{plan.version}</p>'
        )
        body_parts.append(f'<div class="{banner_cls}"><b>TRẠNG THÁI KIỂM CHỨNG: {_html_esc(status_label)}</b><ul>')
        body_parts.extend(f"<li>{rich_fn(line)}</li>" for line in banner_lines)
        body_parts.append("</ul></div>")

        # I. Objectives (MOET Công văn 5512)
        body_parts.append("<h2>I. MỤC TIÊU</h2>")
        body_parts.append("<p><b>1. Về kiến thức:</b></p><ul>")
        body_parts.extend(f"<li>{rich_fn(obj)}</li>" for obj in plan.objectives)
        body_parts.append("</ul>")
        if plan.shared_core_task:
            body_parts.append(f'<p><b>Nhiệm vụ trọng tâm chung (Shared Core):</b> {rich_fn(plan.shared_core_task)}</p>')
        body_parts.append("<p><b>2. Về năng lực:</b></p><ul>")
        body_parts.append(
            "<li>Năng lực toán học: tư duy và lập luận toán học, mô hình hóa toán học, giải quyết vấn đề và giao tiếp toán học theo mức phân hóa.</li>"
        )
        body_parts.append(
            "<li>Năng lực chung: tự chủ và tự học, giao tiếp và hợp tác nhóm theo nhiệm vụ phiếu học tập.</li>"
        )
        body_parts.append("</ul>")
        body_parts.append(
            "<p><b>3. Về phẩm chất:</b> Chăm chỉ (tự giác làm bài), trung thực (báo cáo đúng kết quả), trách nhiệm (hợp tác tích cực trong nhóm).</p>"
        )

        matrix_rows = build_bloom_matrix(plan)
        if matrix_rows:
            body_parts.append("<p><b>4. Ma trận mục tiêu × Thang đo Bloom (2001):</b></p>")
            body_parts.append(
                "<table><thead><tr><th>Mục tiêu</th><th>Mức nhận thức</th><th>Bậc Bloom</th><th>Hoạt động / Tầng</th><th>Tiêu chí đạt</th></tr></thead><tbody>"
            )
            for row in matrix_rows:
                body_parts.append(
                    f"<tr><td>{rich_fn(row['objective'])}</td><td>{_html_esc(row['moet_level'])}</td>"
                    f"<td>{_html_esc(row['bloom_label'])}</td><td>{_html_esc(row['activities_or_tiers'])}</td>"
                    f"<td>{_html_esc(row['assessment_criteria'])}</td></tr>"
                )
            body_parts.append(f"</tbody></table><p><i>{_html_esc(BLOOM_MOET_NOTE)}</i></p>")

        # II. Equipment, materials & class profile
        body_parts.append("<h2>II. THIẾT BỊ DẠY HỌC, HỌC LIỆU VÀ HỒ SƠ LỚP HỌC</h2>")
        equipment_txt = ", ".join(plan.profile.effective_equipment) if plan.profile.effective_equipment else "Bảng lớp"
        profile_rows = [
            ("Đối với Giáo viên", f"KHBD, SGK Toán 10 KNTT, {equipment_txt}, phiếu học tập 3 mức A/B/C."),
            ("Đối với Học sinh", "SGK Toán 10 KNTT, vở ghi, dụng cụ học tập, máy tính cầm tay."),
            ("Thời lượng tiết học", f"{plan.profile.duration_min} phút (đệm {plan.buffer_min} phút)"),
            ("Sĩ số lớp", f"{plan.profile.class_size} học sinh"),
            (
                "Phân hóa 3 nhóm",
                f"A — Hỗ trợ: {plan.profile.support_pct}% | B — Tiêu chuẩn: {plan.profile.standard_pct}% | C — Mở rộng: {plan.profile.extension_pct}%",
            ),
            (
                "Lỗ hổng kiến thức cần ôn",
                ", ".join(plan.profile.effective_learning_gaps) if plan.profile.effective_learning_gaps else "Không có",
            ),
        ]
        body_parts.append("<table><tbody>")
        for k, v in profile_rows:
            body_parts.append(f"<tr><th>{_html_esc(k)}</th><td>{_html_esc(v)}</td></tr>")
        body_parts.append("</tbody></table>")

        # III. 4-column Progress table (5512 4-step cues) on a fresh page with its header
        body_parts.append('<div class="pb">')
        body_parts.append("<h2>III. TIẾN TRÌNH DẠY HỌC</h2>")
        body_parts.append(
            "<table><thead><tr><th>Hoạt động &amp; Thời gian</th><th>Hoạt động của Giáo viên (Chuyển giao &amp; Kết luận)</th><th>Hoạt động của Học sinh (Thực hiện &amp; Báo cáo)</th><th>Sản phẩm dự kiến</th></tr></thead><tbody>"
        )
        total_minutes = 0
        for act in plan.activities:
            total_minutes += act.minutes
            if act.title and act.title.strip().lower() != (act.phase or "").strip().lower():
                time_txt = f"{act.phase}\n{act.title}\n({act.minutes} phút)"
            else:
                time_txt = f"{act.phase}\n({act.minutes} phút)"
            gv_txt = act.teacher_action or act.description
            gv_html = rich_fn(gv_txt)
            if act.teacher_action and act.description and act.description not in act.teacher_action:
                gv_html += f"<br/><b>Mô tả chung:</b> {rich_fn(act.description)}"
            hs_txt = act.student_action or "Thực hiện nhiệm vụ học tập theo hướng dẫn của giáo viên."
            sp_txt = act.expected_product or "Hoàn thành phiếu học tập và thống nhất kết quả."
            body_parts.append(
                f"<tr><td><b>{rich_fn(time_txt)}</b></td><td>{gv_html}</td><td>{rich_fn(hs_txt)}</td><td>{rich_fn(sp_txt)}</td></tr>"
            )
        body_parts.append("</tbody></table>")
        body_parts.append(
            f'<p class="muted"><i>Tổng thời lượng hoạt động: {total_minutes} phút + Đệm: {plan.buffer_min} phút / Ngân sách tiết học: {plan.profile.duration_min} phút.</i></p>'
        )

        # IV. Live Pivot rules
        if plan.pivot_rules:
            body_parts.append("<h2>IV. PHƯƠNG ÁN ĐIỀU PHỐI LINH HOẠT (LIVE PIVOT)</h2><ul>")
            body_parts.extend(f"<li>{rich_fn(rule)}</li>" for rule in plan.pivot_rules)
            body_parts.append("</ul>")

        rubric_rows = build_bloom_rubric(plan)
        if rubric_rows:
            body_parts.append("<h2>Rubric đánh giá nhanh theo 3 mức</h2>")
            body_parts.append(
                "<table><thead><tr><th>Mức độ</th><th>Bậc Bloom</th><th>Tiêu chí đánh giá</th><th>Định hướng tiếp theo</th></tr></thead><tbody>"
            )
            for row in rubric_rows:
                body_parts.append(
                    f"<tr><td><b>{_html_esc(row['level'])}</b></td><td>{_html_esc(row['bloom_range'])}</td>"
                    f"<td>{_html_esc(row['criteria'])}</td><td>{_html_esc(row['next_step'])}</td></tr>"
                )
            body_parts.append("</tbody></table>")
        body_parts.append("</div>")

        # Embedded plots on a dedicated page so heading is never orphaned
        if plot_entries:
            body_parts.append('<div class="pb">')
            body_parts.append("<h2>Hình vẽ / Đồ thị minh họa</h2>")
            for idx, (caption, png_bytes) in enumerate(plot_entries, start=1):
                if katex_mode:
                    b64 = base64.b64encode(png_bytes).decode("ascii")
                    img_tag = f'<img src="data:image/png;base64,{b64}" class="plot-img" />'
                else:
                    img_tag = f'<img src="plot_{idx}.png" width="380"/>'
                body_parts.append(
                    f'<p class="center">{img_tag}</p>'
                    f'<p class="center muted"><i>{rich_fn(caption)}</i></p>'
                )
            body_parts.append("</div>")

        # Differentiated tier worksheets (each on a fresh page)
        if has_tiers:
            for tier in TIER_ORDER:
                items = grouped_tiers[tier]
                if not items:
                    continue
                body_parts.append(
                    _build_pdf_tier_section(
                        plan,
                        tier,
                        items,
                        page_break=True,
                        for_student=False,
                        source_display=source_display,
                        rich_fn=rich_fn,
                    )
                )
        else:
            for idx, entry in enumerate(plan.worksheet):
                heading = (
                    f"PHIẾU HỌC TẬP — MỨC {TIER_LABELS[TIER_ORDER[idx]][0]} ({TIER_LABELS[TIER_ORDER[idx]][1].upper()})"
                    if idx < len(TIER_ORDER)
                    else f"PHIẾU HỌC TẬP — PHẦN {idx + 1}"
                )
                body_parts.append('<div class="pb">')
                body_parts.append(f'<h1 class="center">{_html_esc(heading)}</h1>')
                body_parts.append(f'<p class="center muted">Bài học: {_html_esc(clean_title)} · {_html_esc(source_display)}</p>')
                body_parts.append(f"<p>{rich_fn(entry)}</p>")
                body_parts.append("</div>")

        if plan.exit_ticket:
            body_parts.append(
                _build_pdf_exit_ticket_section(
                    plan,
                    for_student=False,
                    source_display=source_display,
                    rich_fn=rich_fn,
                )
            )

        # Separate Teacher Answer Key page
        body_parts.append('<div class="pb">')
        body_parts.append('<h1 class="center">ĐÁP ÁN DÀNH CHO GIÁO VIÊN</h1>')
        if plan.answer and not (has_tiers and _is_meta_placeholder_answer(plan.answer)):
            body_parts.append(f"<h2>Đáp án trọng tâm chung</h2><p>{rich_fn(plan.answer)}</p>")
        if has_tiers:
            for tier in TIER_ORDER:
                items = grouped_tiers[tier]
                if not items:
                    continue
                code, label = TIER_LABELS[tier]
                body_parts.append(f"<h2>Đáp án mức {_html_esc(code)} — {_html_esc(label)}</h2>")
                for idx, (act, task) in enumerate(items, start=1):
                    body_parts.append(
                        f"<p><b>{idx}. [{rich_fn(act.title)}]</b> {rich_fn(task.answer)}</p>"
                    )
        if plan.exit_ticket:
            body_parts.append("<h2>Đáp án Phiếu kiểm tra nhanh (Exit Ticket)</h2>")
            for idx, item in enumerate(plan.exit_ticket, start=1):
                body_parts.append(
                    f"<p><b>{_html_esc(item.id or f'ET{idx}')} [{_html_esc(format_bloom_badge(item.bloom_level))}]:</b> {rich_fn(item.answer)}</p>"
                )

        source_ids = _collect_source_chunk_ids(plan)
        if source_ids:
            citation_pages = _resolve_citation_page_map(plan, lookup)
            body_parts.append("<h2>Danh mục nguồn trích dẫn SGK</h2>")
            body_parts.append(
                "<table><thead><tr><th>Mã nguồn (chunk_id)</th><th>Vị trí học liệu</th><th>Trang in SGK</th></tr></thead><tbody>"
            )
            for cid in source_ids:
                cid_txt, loc_txt, page_txt = _describe_source_chunk(cid, lookup, citation_pages)
                body_parts.append(
                    f"<tr><td>{_html_esc(cid_txt)}</td><td>{_html_esc(loc_txt)}</td><td>{_html_esc(page_txt)}</td></tr>"
                )
            body_parts.append("</tbody></table>")
        body_parts.append("</div>")

    if katex_mode and katex_dist_dir is not None:
        katex_url = katex_dist_dir.as_uri()
        css = """
@page { size: A4; margin: 14mm 14mm 15mm 14mm; }
body { font-family: 'Times New Roman', 'DejaVu Serif', Georgia, serif; font-size: 10.5pt; line-height: 1.48; color: #172b23; margin: 0; }
h1 { font-size: 14.5pt; color: #1b365d; margin: 0 0 6pt 0; break-after: avoid; }
h2 { font-size: 12pt; color: #1f4e79; margin: 12pt 0 5pt 0; break-after: avoid; }
h3 { font-size: 10.8pt; color: #2e5b88; margin: 9pt 0 4pt 0; break-after: avoid; }
p { margin: 0 0 5pt 0; }
ul { margin: 2pt 0 7pt 16pt; padding: 0; }
li { margin: 0 0 3pt 0; }
.center { text-align: center; }
.muted { color: #526071; font-size: 9.2pt; }
.student-line { margin: 6pt 0 8pt 0; }
.write-line { color: #64748b; margin: 3pt 0; overflow: hidden; white-space: nowrap; }
.pb { break-before: page; page-break-before: always; }
.banner { padding: 7pt 10pt; margin: 8pt 0; border: 1px solid #cbd5e1; border-left: 3.5pt solid #1f4e79; background: #f8fafc; break-inside: avoid; }
.banner.warn { border-color: #e6c38d; border-left: 3.5pt solid #d99b26; background: #fffbf2; }
table { width: 100%; border-collapse: collapse; margin: 6pt 0 10pt 0; font-size: 9.4pt; }
thead { display: table-header-group; }
tr { break-inside: avoid; }
th, td { border: 1px solid #cbd5e1; padding: 5pt 6pt; text-align: left; vertical-align: top; word-break: break-word; }
th { border-bottom: 1.5pt solid #1b365d; background: #eef3f9; color: #1b365d; font-weight: bold; }
.katex { font-size: 1.04em; }
.katex-display-math { display: block; text-align: center; margin: 5pt 0; }
.plot-img { max-width: 380pt; width: auto; height: auto; display: inline-block; }
"""
        katex_script = """
<script>
window.__katexReady = (function () {
  if (typeof katex === 'undefined') return true;
  document.querySelectorAll('.katex-math').forEach(function (el) {
    var tex = el.getAttribute('data-tex') || '';
    var displayMode = el.getAttribute('data-display') === '1';
    try {
      katex.render(tex, el, {
        displayMode: displayMode,
        throwOnError: true,
        strict: 'ignore',
        output: 'html'
      });
    } catch (_err) {
      // Keep clean pre-rendered fallback HTML inside el on malformed TeX
    }
  });
  return true;
})();
</script>
"""
        pdf_title = build_export_filename(plan, "pdf", include_answers=include_answers)
        return (
            f"<!doctype html><html><head><meta charset='utf-8'><title>{_html_esc(pdf_title)}</title>"
            f'<link rel="stylesheet" href="{katex_url}/katex.min.css">'
            f'<script src="{katex_url}/katex.min.js"></script>'
            f"<style>{css}</style></head><body>{''.join(body_parts)}{katex_script}</body></html>"
        )

    css = """
@font-face { font-family: 'VN'; src: url('DejaVuSans.ttf'); font-weight: normal; font-style: normal; }
@font-face { font-family: 'VN'; src: url('DejaVuSans-Bold.ttf'); font-weight: bold; font-style: normal; }
@font-face { font-family: 'VN'; src: url('DejaVuSans-Oblique.ttf'); font-weight: normal; font-style: italic; }
body { font-family: 'VN', sans-serif; font-size: 9.8pt; line-height: 1.45; color: #172b23; }
h1 { font-size: 14.5pt; color: #1b365d; margin: 0 0 6pt 0; }
h2 { font-size: 11.8pt; color: #1f4e79; margin: 12pt 0 5pt 0; }
h3 { font-size: 10.5pt; color: #2e5b88; margin: 9pt 0 4pt 0; }
p { margin: 0 0 5pt 0; }
ul { margin: 2pt 0 7pt 14pt; padding: 0; }
li { margin: 0 0 3pt 0; }
.center { text-align: center; }
.muted { color: #526071; font-size: 9pt; }
.student-line { margin: 6pt 0 8pt 0; }
.write-line { color: #64748b; margin: 3pt 0; }
.pb { page-break-before: always; }
.banner { padding: 7pt 10pt; margin: 8pt 0; border: 1px solid #cbd5e1; border-left: 3.5pt solid #1f4e79; background: #ffffff; }
.banner.warn { border-color: #e6c38d; border-left: 3.5pt solid #d99b26; background: #ffffff; }
table { width: 100%; border-collapse: collapse; margin: 6pt 0 10pt 0; font-size: 9pt; }
th, td { border: 1px solid #cbd5e1; padding: 5pt 6pt; text-align: left; vertical-align: top; }
th { border-bottom: 1.5pt solid #1b365d; color: #1b365d; font-weight: bold; }
"""
    return f"<!doctype html><html><head><meta charset='utf-8'><style>{css}</style></head><body>{''.join(body_parts)}</body></html>"


def export_pdf(
    plan: LessonPlan,
    *,
    include_answers: bool = True,
    chunk_lookup: Mapping[str, TextbookChunk] | None = None,
    plot_images: Sequence[Path | str | bytes | tuple[str, Path | str | bytes]] | None = None,
    auto_render_plots: bool = True,
) -> bytes:
    """Export ``LessonPlan`` to a compact A4 PDF (offline KaTeX via Chromium, PyMuPDF fallback)."""
    if not include_answers:
        plan = student_safe_plan(plan)
    lookup = chunk_lookup if chunk_lookup is not None else load_chunk_lookup()
    plot_entries = _resolve_plot_entries(
        plan,
        include_answers=include_answers,
        plot_images=plot_images,
        auto_render_plots=auto_render_plots,
    )

    if is_chromium_katex_available():
        katex_dir = find_katex_dist_dir()
        if katex_dir is not None:
            katex_html = _build_pdf_html(
                plan,
                include_answers=include_answers,
                lookup=lookup,
                plot_entries=plot_entries,
                use_katex=True,
                katex_dist_dir=katex_dir,
            )
            pdf_bytes = render_html_to_pdf_chromium(katex_html)
            if pdf_bytes and pdf_bytes.startswith(b"%PDF-"):
                return pdf_bytes
            logger.warning("Falling back to PyMuPDF Story PDF renderer.")

    html_doc = _build_pdf_html(
        plan,
        include_answers=include_answers,
        lookup=lookup,
        plot_entries=plot_entries,
        use_katex=False,
    )

    ttf_dir = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
    archive = pymupdf.Archive(ttf_dir)
    for idx, (_caption, png_bytes) in enumerate(plot_entries, start=1):
        archive.add(png_bytes, f"plot_{idx}.png")

    story = pymupdf.Story(html=html_doc, archive=archive)
    raw_buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(raw_buf)
    rect = pymupdf.paper_rect("a4")
    where = rect + (40, 40, -40, -40)
    more = 1
    while more:
        dev = writer.begin_page(rect)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()

    doc = pymupdf.open(stream=raw_buf.getvalue(), filetype="pdf")
    try:
        doc.subset_fonts()
        return doc.tobytes(garbage=4, deflate=True)
    finally:
        doc.close()
