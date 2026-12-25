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

import html
import io
import logging
import os
import re
import unicodedata
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass, field, replace
from functools import lru_cache
from itertools import groupby
from pathlib import Path
from typing import Mapping, Sequence

import matplotlib
import pymupdf
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt, RGBColor
from matplotlib import font_manager

from .bloom import (
    BLOOM_MOET_NOTE,
    build_bloom_matrix,
    build_bloom_rubric,
    format_bloom_badge,
    format_moet_level,
    resolve_tier_bloom,
)
from .ingest import DEFAULT_SYLLABUS_PATH, load_syllabus
from .math_verifier import verify_plan_math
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
_VIETNAMESE_LETTER_RE = re.compile(r"[À-ỹ]")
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
    english_count = 0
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
        if code not in _EXPORT_WARNING_MESSAGES and not _VIETNAMESE_LETTER_RE.search(detail):
            english_count += 1  # reviewer notes that the model wrote in English
            continue
        summarized.append(_EXPORT_WARNING_MESSAGES.get(code, detail or text))

    if english_count > 0:
        summarized.append(
            f"Bước phản biện tự động còn {english_count} góp ý chưa xử lý; xem chi tiết ở phần cảnh báo trên trang web."
        )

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
        for marker in ("trường answer", "trong từng tier", "tier.answer", "field answer", "see tier")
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
    r"(?<![A-Za-z0-9_])([CAP]_(\{[^{}]+\}|[0-9n])\^(\{[^{}]+\}|[0-9k])|P_(\{[^{}]+\}|[0-9]+|n)|[Δδ]_[A-Za-z]|C_R(?=\())(?![A-Za-z0-9_])"
)
# Models often forget the $ around math, so powers such as x^2 and commands such as \exists appear in plain text.
_BARE_POWER_RE = re.compile(r"(?<=[A-Za-z0-9)])\^(?:\{([^{}]+)\}|\(([^()\s]{1,8})\)|([+-]?\d+|[nk](?![A-Za-z0-9])))")
# Notation typed without LaTeX, as in the syllabus: "Delta > 0", "|A cap B|", "sqrt(f(x))", "A_bar".
_TYPED_MATH = (
    (re.compile(r"<="), "≤"), (re.compile(r">="), "≥"), (re.compile(r"!="), "≠"),
    (re.compile(r"(?<![\\A-Za-z])Delta(?![A-Za-z])"), "Δ"), (re.compile(r"(?<![\\A-Za-z])Omega(?![A-Za-z])"), "Ω"),
    (re.compile(r"(?<![\\A-Za-z])delta(?=_[a-z]\b)"), "δ"), (re.compile(r"(?<![\\A-Za-z])sqrt(?=\()"), "√"),
    (re.compile(r"(?<=\b[A-Z]) cap (?=[A-Z]\b)"), " ∩ "), (re.compile(r"(?<=\b[A-Z]) cup (?=[A-Z]\b)"), " ∪ "),
    (re.compile(r"(?<=thuộc )\(in\)"), "(∈)"), (re.compile(r"(?<=tập con )\(subset\)"), "(⊂)"),
    (re.compile(r"\b([A-Z])_bar\b"), lambda match: _normalize_latex_expr(rf"\overline{{{match[1]}}}")),
)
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
    (r"\gamma", "γ"),
    (r"\delta", "δ"),
    (r"\varepsilon", "ε"),
    (r"\epsilon", "ε"),
    (r"\lambda", "λ"),
    (r"\mu", "μ"),
    (r"\sigma", "σ"),
    (r"\varphi", "φ"),
    (r"\max", "max"),
    (r"\min", "min"),
    (r"\prod", "∏"),
    (r"\degree", "°"),
    (r"\circ", "∘"),
    (r"\div", "÷"),
    (r"\sum", "∑"),
    (r"\in", "∈"),
    (r"\to", "→"),
)
_LATEX_NOISE_RE = re.compile(r"\\(?:left|right|[Bb]igg?[lr]?)(?![A-Za-z])")
_LATEX_SPACING_RE = re.compile(r"\\(?:quad|qquad|,|;|!|:| )")
# A numerator or denominator that needs brackets once the fraction is written on one line.
_COMPOUND_RE = re.compile(r"[+\-*/ ±·×]|\\(?:pm|mp|cdot|times|cup|cap|setminus)")
_DEGREE_RE = re.compile(r"\^(?:\{\s*\\circ\s*\}|\\circ)")
_TILDE_RE = re.compile(r"\\(?:tilde\s*|~)(?:\{([^{}])\}|([A-Za-z]))")
_CHOOSE_RE = re.compile(r"\{\s*(\w+)\s*\\choose\s*(\w+)\s*\}")
# Some models write the two characters "\n" instead of a line break; \neq, \neg and \nmid stay untouched.
_LITERAL_NEWLINE_RE = re.compile(r"\\n(?=[A-ZĐÀ-Ỹ0-9(\-+•])")
_BRACED_CMD_RE = re.compile(r"\\(?:text|mathrm|textbf|operatorname)\{([^{}]*)\}")
_OVERLINE_RE = re.compile(r"\\(?:overline|bar)(?:\{([^{}]*)\}|\s*([A-Za-z]))")
_BARE_MATHBB_RE = re.compile(r"\\mathbb\s*([A-Z])")
_RELATION_RE = re.compile(r"\s*([⇒⇔→∈∉⊂⊆⊃⊇∪∩≤≥≠≈≡])\s*")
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
                        if _COMPOUND_RE.search(num_s):
                            num_s = f"({num_s})"
                        if _COMPOUND_RE.search(den_s) or "(" in den_s:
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
                elif j + 1 < n and expr[j].isdigit() and (den_g := _read_braced_group(expr, j + 1)) is not None:
                    out.append(f"{expr[j]}/{den_g[0]}")
                    i = den_g[1]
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
            grp = _read_braced_group(expr, j)
            if grp is not None:
                inner, j2 = grp
                inner_s = _replace_frac_and_sqrt(inner).strip()
                out.append(f"√{inner_s}" if len(inner_s) == 1 else f"√({inner_s})")
                i = j2
                continue
            if j < n and expr[j].isalnum():
                out.append(f"√{expr[j]}")
                i = j + 1
                continue
        out.append(expr[i])
        i += 1
    return "".join(out)


def _overline(text: str) -> str:
    """Draw P̄ with a macron and longer expressions with a line over every character."""
    if len(text) <= 1:
        return f"{text}\u0304" if text else ""
    return re.sub(r"(?<![\^_])([^\^_{}\\])", "\\1\u0305", text)


def _normalize_latex_expr(expr: str) -> str:
    cleaned = expr.strip()
    cleaned = re.sub(r"(?<!\\)\bDelta\b", "Δ", cleaned)
    cleaned = re.sub(r"(?<!\\)\bOmega\b", "Ω", cleaned)
    cleaned = cleaned.replace("½", "1/2").replace("¼", "1/4").replace("¾", "3/4")
    cleaned = _DEGREE_RE.sub("°", cleaned)
    cleaned = re.sub(r"\s*\\setminus\s*(?=[A-Za-z])", r" \\setminus ", cleaned)
    cleaned = _BARE_MATHBB_RE.sub(r"\\mathbb{\1}", cleaned)
    cleaned = _TILDE_RE.sub(lambda m: f"{m.group(1) or m.group(2)}\u0303", cleaned)
    cleaned = _CHOOSE_RE.sub(r"C_{\1}^{\2}", cleaned)
    cleaned = _CASES_RE.sub(_flatten_cases, cleaned)
    cleaned = _BINOM_RE.sub(r"C_{\1}^{\2}", cleaned)
    cleaned = _replace_frac_and_sqrt(cleaned)
    cleaned = _BRACED_CMD_RE.sub(r"\1", cleaned)
    cleaned = _LATEX_NOISE_RE.sub("", cleaned)
    cleaned = _LATEX_SPACING_RE.sub(" ", cleaned)
    for src, target in _LATEX_SYMBOL_MAP:
        cleaned = re.sub(re.escape(src) + r"(?![A-Za-z])", lambda _m, t=target: t, cleaned)
    cleaned = _RELATION_RE.sub(r" \1 ", cleaned)
    cleaned = re.sub(r"(?<=\S)([±·×]) +(?=\S)", r"\1", cleaned)  # "a\\pm d" is a±d, not "a± d"
    cleaned = _OVERLINE_RE.sub(lambda m: _overline((m.group(1) or m.group(2) or "").strip()), cleaned)
    cleaned = cleaned.replace(r"\%", "%").replace(r"\+", "+").replace(r"\{", "{").replace(r"\}", "}")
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


def _repair_control_characters(text: str) -> str:
    """Restore commands such as \\frac whose backslash was read as a JSON escape, and drop what Word rejects."""
    text = text.replace("\f", r"\f").replace("\b", r"\b")
    text = re.sub(r"\t(?=imes|ext|ilde|frac|o\b)", r"\\t", text)
    return re.sub(r"[\x00-\x09\x0b-\x1f\x7f]", " ", text)


def _tokenize_rich_math(text: str | None) -> list[tuple[str, str]]:
    """Convert delimited LaTeX and bare C_n^k/A_n^k/P_n into (kind, content) segments."""
    if not text:
        return []
    raw = _LITERAL_NEWLINE_RE.sub("\n", _repair_control_characters(str(text)))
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
            push("sup", bm.group(1) or bm.group(2) or bm.group(3))
            p = bm.end()
        push("text", chunk[p:])

    def emit_plain(chunk: str) -> None:
        chunk = chunk.replace("<=>", "⇔").replace("=>", "⇒").replace(r"\%", "%")
        for pattern, symbol in _TYPED_MATH:
            chunk = pattern.sub(symbol, chunk)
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


def _add_rich_runs(paragraph, text: str | None, *, bold: bool = False, italic: bool = False) -> None:
    """Append python-docx runs with superscript/subscript, Unicode math symbols, and line breaks."""
    if not text:
        return
    for kind, content in _tokenize_rich_math(text):
        for line_idx, line in enumerate(content.split("\n")):
            if line_idx > 0:
                paragraph.add_run().add_break()
            if not line:
                continue
            run = paragraph.add_run(line)
            if bold:
                run.bold = True
            if italic:
                run.italic = True
            if kind == "sup":
                run.font.superscript = True
            elif kind == "sub":
                run.font.subscript = True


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


# ---------------------------------------------------------------------------
# Printed layout shared by DOCX and PDF (follows a teacher's KHBD sample, Công văn 5512)
#
# The lesson plan is first turned into plain blocks, then each format draws the same blocks.
# Sections I–IV match the sample; answers, Bloom tables, live pivot and sources follow as extra sections.
# ---------------------------------------------------------------------------

_CHAPTER_TITLES: dict[str, str] = {
    "I": "Mệnh đề và tập hợp",
    "II": "Bất phương trình và hệ bất phương trình bậc nhất hai ẩn",
    "V": "Các số đặc trưng của mẫu số liệu không ghép nhóm",
    "VI": "Hàm số, đồ thị và ứng dụng",
    "VIII": "Đại số tổ hợp",
    "IX": "Tính xác suất theo định nghĩa cổ điển",
}
_BLOOM_STEPS: dict[str, str] = {"remember": "Bậc 1", "understand": "Bậc 2", "apply": "Bậc 3"}
_PHASE_TITLES: tuple[tuple[str, str], ...] = (
    ("khởi động", "Mở đầu (Khởi động)"),
    ("hình thành kiến thức", "Hình thành kiến thức mới"),
    ("luyện tập", "Luyện tập"),
    ("vận dụng", "Vận dụng"),
)
_ROMAN = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X")
_DOTS = "." * 112

_STEP_NAMES = ("Chuyển giao", "Thực hiện", "Báo cáo, thảo luận", "Kết luận, nhận định")
_STEP_DEFAULTS = (
    "GV giao nhiệm vụ và nêu rõ thời gian thực hiện.",
    "HS thực hiện nhiệm vụ; GV quan sát, hỗ trợ khi cần.",
    "GV mời đại diện HS trình bày; các HS khác nhận xét, bổ sung.",
    "GV nhận xét, đối chiếu với sản phẩm ở mục c) và chốt kiến thức.",
)
_TEACHER_STEP_RE = re.compile(
    r"(?P<s1>đi quanh|quan sát|theo dõi|giám sát|di chuyển|đến nhóm|đi tới|hỗ trợ trực tiếp|hỗ trợ nhóm|gợi mở)"
    r"|(?P<s2>\bgọi\b|\bmời\b|đại diện|báo cáo|trình bày|thu thập|thu phiếu|kiểm tra nhanh)"
    r"|(?P<s3>\bchốt\b|kết luận|nhận xét|phản hồi|tổng kết|khái quát|chuẩn hóa|nhấn mạnh|giải thích|chữa bài)",
    re.IGNORECASE,
)
_STUDENT_STEP_RE = re.compile(
    r"(?P<s2>đại diện|báo cáo|trình bày|đối chiếu|nhận xét|chia sẻ|nộp (?:bài|phiếu|cho))"
    r"|(?P<s3>\bchốt\b|rút ra kết luận|ghi nhận kết luận)",
    re.IGNORECASE,
)
_SENTENCE_END_RE = re.compile(r"(?<=[.!?;])\s+(?=[A-ZĐÀ-Ỹ])")
_TEACHER_SUBJECT_RE = re.compile(r"(?:giáo viên|gv|học sinh|hs|cả lớp|toàn lớp|mỗi|các|sau|trước|trong|khi|đầu tiên|nếu)\b", re.IGNORECASE)
_STUDENT_SUBJECT_RE = re.compile(
    r"(?:học sinh|hs|cả lớp|toàn lớp|mỗi|các|từng|nhóm|đại diện|cá nhân|trong|sau|trước|khi|một|hai)\b", re.IGNORECASE
)

Run = tuple[str, str]  # (text, style) where style mixes "b" bold, "i" italic, "u" underline


@dataclass(frozen=True)
class _Para:
    runs: tuple[Run, ...]
    indent: int = 0  # 0 = margin, 1 = "a) Mục tiêu", 2 = "- Chuyển giao"
    heading: int = 0
    center: bool = False
    page_break: bool = False
    keep_next: bool = False  # never leave this line alone at the bottom of a page


@dataclass(frozen=True)
class _Letterhead:
    left: tuple[_Para, ...]
    right: tuple[_Para, ...]


@dataclass(frozen=True)
class _Table:
    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    widths: tuple[int, ...]  # percent


@dataclass(frozen=True)
class _Box:
    """Bordered worksheet: a centred title cell above the questions."""

    title: tuple[str, ...]
    body: tuple[_Para, ...]
    page_break: bool = False


@dataclass(frozen=True)
class _Picture:
    caption: str
    png: Path | str | bytes


_Block = _Para | _Letterhead | _Table | _Box | _Picture


def _text(text: str, style: str = "", **options: object) -> _Para:
    return _Para(runs=((text, style),), **options)  # type: ignore[arg-type]


def _heading(text: str, level: int = 1, *, page_break: bool = False) -> _Para:
    return _Para(runs=((text, "b"),), heading=level, page_break=page_break, keep_next=True)


def _labelled(label: str, text: str, *, indent: int = 1, style: str = "b") -> _Para:
    return _Para(runs=((f"{label}: ", style), (text, "")), indent=indent)


def _lines(text: str, *, indent: int = 0) -> list[_Para]:
    """One paragraph per line, so that a long worksheet can continue on the next page."""
    lines = [line.strip() for line in _LITERAL_NEWLINE_RE.sub("\n", text).split("\n") if line.strip()]
    if any(line.count("$") % 2 or r"\[" in line for line in lines):
        lines = [text]  # a formula spans several lines
    return [_text(line, indent=indent) for line in lines]


def _upper_title(title: str) -> str:
    # Upper-casing a title that contains LaTeX would break its commands.
    return title if re.search(r"[$\\]", title) else title.upper()


def _lesson_heading(plan: LessonPlan) -> tuple[str | None, str]:
    """Return the chapter line and the lesson line, e.g. ``CHƯƠNG VI. …`` and ``BÀI 16: …``."""
    lesson_id = (plan.lesson_id or "").strip().upper()
    entry = _cached_syllabus_lookup().get(lesson_id)
    title = _upper_title(_clean_display_title(plan.title))
    if entry is None:
        return None, title
    chapter = str(getattr(entry, "chapter", ""))
    chapter_title = _CHAPTER_TITLES.get(chapter)
    chapter_line = f"CHƯƠNG {chapter}. {chapter_title.upper()}" if chapter_title else f"CHƯƠNG {chapter}"
    if lesson_id.endswith("_REV"):
        return chapter_line, title
    return chapter_line, f"BÀI {getattr(entry, 'lesson_order', '')}: {title}"


def _period_text(plan: LessonPlan) -> str:
    minutes = plan.profile.duration_min
    return f"{minutes // 45:02d} tiết ({minutes} phút)" if minutes % 45 == 0 else f"{minutes} phút"


def _objective_texts(plan: LessonPlan) -> dict[str, str]:
    """Map objective IDs to text; teacher-written objectives get IDs that end with their position."""
    lesson_id = (plan.lesson_id or "").strip().upper()
    entry = _cached_syllabus_lookup().get(lesson_id)
    texts = {objective.id: objective.text for objective in getattr(entry, "objectives", [])}
    for idx, text in enumerate(plan.objectives, start=1):
        texts[f"{lesson_id}_CUSTOM_{idx}"] = texts[f"{lesson_id}_OBJ_{idx}"] = text
    return texts


def _decapitalize(text: str) -> str:
    return text[0].lower() + text[1:] if len(text) > 1 and text[0].isupper() and not text[1].isupper() else text


def _with_subject(text: str, subject: str, has_subject: re.Pattern[str]) -> str:
    """Start an instruction with "GV"/"HS" unless it already names who acts."""
    text = re.sub(r"^(?:Giáo viên|GV)(?=\s)", "GV", text.strip())
    if not text or has_subject.match(text) or not text[0].isalpha():
        return text
    return f"{subject} {_decapitalize(text)}"


def _split_into_steps(text: str, pattern: re.Pattern[str], first_step: int) -> dict[int, str]:
    """Share the sentences among the four 5512 steps without rewording, dropping or reordering any."""
    sentences: list[str] = []
    for part in _SENTENCE_END_RE.split(text.strip()):
        if sentences and sentences[-1].count("$") % 2:
            sentences[-1] += f" {part}"  # the split point was inside a formula
        else:
            sentences.append(part)
    found: list[int | None] = []
    for sentence in sentences:
        match = pattern.search(sentence)
        found.append(int(match.lastgroup[1]) if match and match.lastgroup else None)
    found[0] = first_step
    steps: dict[int, list[str]] = {}
    current = first_step
    for idx, sentence in enumerate(sentences):
        step = found[idx]
        later = [value for value in found[idx + 1 :] if value is not None]
        if step is not None and step > current and all(value >= step for value in later):
            current = step
        steps.setdefault(current, []).append(sentence)
    return {step: " ".join(parts) for step, parts in steps.items()}


def _teaching_steps(activity: Activity) -> list[tuple[str, str]]:
    teacher = _split_into_steps(activity.teacher_action or activity.description or _STEP_DEFAULTS[0], _TEACHER_STEP_RE, 0)
    student = _split_into_steps(activity.student_action or _STEP_DEFAULTS[1], _STUDENT_STEP_RE, 1)
    steps: list[tuple[str, str]] = []
    for step, name in enumerate(_STEP_NAMES):
        parts = [
            _with_subject(teacher.get(step, ""), "GV", _TEACHER_SUBJECT_RE),
            _with_subject(student.get(step, ""), "HS", _STUDENT_SUBJECT_RE),
        ]
        if step == 1:
            parts.reverse()
        steps.append((name, " ".join(part for part in parts if part) or _STEP_DEFAULTS[step]))
    return steps


def _textbook_pages(
    chunk_ids: Sequence[str], lookup: Mapping[str, TextbookChunk], pages: Mapping[str, int]
) -> str:
    """Return e.g. ``SGK Tập 1, trang 6, 7`` from verified pages only."""
    by_volume: dict[int, set[int]] = {}
    for cid in chunk_ids:
        if cid in pages and cid in lookup:
            by_volume.setdefault(lookup[cid].volume, set()).add(pages[cid])
    return "; ".join(
        f"SGK Tập {volume}, trang {', '.join(str(page) for page in sorted(found))}"
        for volume, found in sorted(by_volume.items())
    )


def _tier_name(tier: TierName) -> str:
    code, label = TIER_LABELS[tier]
    return f"Mức {code} – {label}"


def _knowledge_blocks(plan: LessonPlan) -> list[_Block]:
    levels: dict[str, list[str]] = {}
    for objective, row in zip(plan.objectives, build_bloom_matrix(plan)):
        level = row["bloom_level"]
        levels.setdefault(f"{format_moet_level(level)} ({_BLOOM_STEPS.get(level, 'Bậc 4+')})", []).append(objective)
    blocks: list[_Block] = []
    for name in sorted(levels, key=lambda value: value.split("Bậc ")[1]):
        objectives = levels[name]
        if len(objectives) == 1:
            blocks.append(_labelled(f"- {name}", objectives[0]))
            continue
        blocks.append(_text(f"- {name}:", "b", indent=1, keep_next=True))
        blocks.extend(_text(f"+ {objective}", indent=2) for objective in objectives)
    return blocks


def _activity_blocks(
    plan: LessonPlan, number: int, activity: Activity, objectives: Mapping[str, str], textbook_pages: str
) -> list[_Block]:
    phase = next((title for key, title in _PHASE_TITLES if key in activity.phase.lower()), activity.phase)
    goals = [objectives[oid].strip().rstrip(".;") for oid in activity.objective_ids if oid in objectives]
    goal_text = "HS " + "; ".join(_decapitalize(goal) for goal in goals) + "." if goals else activity.description
    blocks: list[_Block] = [
        _heading(f"{number}. Hoạt động {number}: {phase} – {activity.minutes} phút", 2),
        _text(f"Nội dung: {activity.title}", "bi", keep_next=True),
        _labelled("a) Mục tiêu", goal_text or activity.title),
        _Para(
            runs=(
                ("b) Nội dung: ", "b"),
                (activity.description or activity.title, ""),
                (f" ({textbook_pages})" if textbook_pages else "", "i"),
            ),
            indent=1,
        ),
    ]
    if activity.shared_core:
        blocks.append(_labelled("+ Nhiệm vụ chung cả lớp", activity.shared_core, indent=2, style="i"))
    for task in activity.tiers:
        level = format_moet_level(resolve_tier_bloom(task))
        blocks.append(_labelled(f"+ {_tier_name(task.tier)} ({level})", task.task, indent=2, style="i"))
    blocks.append(
        _labelled("c) Sản phẩm", activity.expected_product or "Bài làm và câu trả lời của HS đúng trọng tâm hoạt động.")
    )
    blocks.append(_text("d) Tổ chức thực hiện:", "b", indent=1, keep_next=True))
    blocks.extend(_labelled(f"- {name}", text, indent=2, style="i") for name, text in _teaching_steps(activity))
    return blocks


def _name_line(for_student: bool) -> str:
    if for_student:
        return "Họ và tên: ............................................  Lớp: ............  Nhóm: ............"
    return "Nhóm: ......................"


def _answer_lines(for_student: bool, count: int) -> list[_Para]:
    return [_text(f"Trả lời: {_DOTS}"), *(_text(f"{_DOTS}................") for _ in range(count - 1 if for_student else 1))]


def _worksheet_boxes(plan: LessonPlan, *, for_student: bool) -> list[_Box]:
    """Build one bordered worksheet per tier (or per worksheet entry in plans without tiers)."""
    lesson_line = [_clean_display_title(plan.title)] if for_student else []
    boxes: list[_Box] = []

    def add(title: str, minutes: int, body: list[_Para]) -> None:
        time_text = f" (Thời gian: {minutes} phút)" if minutes else ""
        boxes.append(
            _Box(
                title=(f"PHIẾU HỌC TẬP SỐ {len(boxes) + 1} – {title}{time_text}", *lesson_line, _name_line(for_student)),
                body=tuple(body),
                page_break=for_student and bool(boxes),
            )
        )

    grouped = _collect_tiered_tasks(plan)
    if not _has_structured_tiers(grouped):
        for idx, entry in enumerate(plan.worksheet):
            code, label = TIER_LABELS[TIER_ORDER[idx]] if idx < len(TIER_ORDER) else ("", "")
            title = f"MỨC {code} ({label.upper()})" if code else f"PHẦN {idx + 1}"
            add(title, 0, [*_lines(entry), *_answer_lines(for_student, 12)])
        return boxes

    for tier in TIER_ORDER:
        items = grouped[tier]
        if not items:
            continue
        code, label = TIER_LABELS[tier]
        body: list[_Para] = []
        if plan.shared_core_task:
            body.append(_labelled("Nhiệm vụ chung cả lớp", plan.shared_core_task, indent=0))
        for idx, (activity, task) in enumerate(items, start=1):
            level = format_moet_level(resolve_tier_bloom(task))
            prefix = f"Nhiệm vụ {idx}" if len(items) > 1 else "Nhiệm vụ"
            body.append(_text(f"{prefix} ({level}): {activity.title}", "b"))
            body.extend(_lines(task.task))
            if task.hints:
                body.append(_text("Gợi ý:", "i"))
                body.extend(_text(f"+ {hint}", indent=1) for hint in task.hints)
            body.extend(_answer_lines(for_student, 12 if len(items) == 1 else 6))
        add(f"MỨC {code} ({label.upper()})", sum(activity.minutes for activity, _ in items), body)
    return boxes


def _exit_ticket_box(plan: LessonPlan, *, for_student: bool) -> _Box:
    body: list[_Para] = []
    for idx, item in enumerate(plan.exit_ticket, start=1):
        body.append(_labelled(f"Câu {idx} ({format_moet_level(item.bloom_level)})", item.question, indent=0))
        body.extend(_text(option, indent=1) for option in item.options)
        body.append(_text(f"Trả lời: {_DOTS}"))
    lesson_line = [_clean_display_title(plan.title)] if for_student else []
    return _Box(
        title=("PHIẾU KIỂM TRA NHANH CUỐI GIỜ (EXIT TICKET)", "(Thời gian: 3–5 phút)", *lesson_line, _name_line(for_student)),
        body=tuple(body),
        page_break=for_student,
    )


def _student_blocks(plan: LessonPlan) -> list[_Block]:
    """Worksheets and exit ticket only: this edition never carries answers or teacher notes."""
    blocks: list[_Block] = list(_worksheet_boxes(plan, for_student=True))
    if plan.exit_ticket:
        blocks.append(_exit_ticket_box(plan, for_student=True))
    return blocks


def _answer_key_blocks(plan: LessonPlan, plots: Sequence[tuple[str, Path | str | bytes]]) -> list[_Block]:
    grouped = _collect_tiered_tasks(plan)
    has_tiers = _has_structured_tiers(grouped)
    parts: list[tuple[str, list[_Block]]] = []
    if plan.answer and not (has_tiers and _is_meta_placeholder_answer(plan.answer)):
        parts.append(("Đáp án trọng tâm chung", [_text(plan.answer, indent=1)]))
    sheet = 0
    for tier in TIER_ORDER:
        items = grouped[tier]
        if not items:
            continue
        sheet += 1
        answers: list[_Block] = []
        for activity, task in items:
            if len(items) > 1:
                answers.append(_text(f"- {activity.title}:", "i", indent=1))
            answers.append(_text(task.answer, indent=1))
            if task.expected_product:
                answers.append(_labelled("Sản phẩm cần đạt", task.expected_product, style="i"))
        parts.append((f"Đáp án phiếu học tập số {sheet} ({_tier_name(tier)})", answers))
    if plan.exit_ticket:
        parts.append(
            (
                "Đáp án phiếu kiểm tra nhanh (Exit Ticket)",
                [
                    _labelled(f"Câu {idx} ({format_moet_level(item.bloom_level)})", item.answer)
                    for idx, item in enumerate(plan.exit_ticket, start=1)
                ],
            )
        )
    if plots:
        parts.append(("Hình vẽ / Đồ thị minh họa", [_Picture(caption, png) for caption, png in plots]))
    return [
        block
        for idx, (title, content) in enumerate(parts, start=1)
        for block in (_heading(f"{idx}. {title}", 2), *content)
    ]


def _bloom_blocks(plan: LessonPlan) -> list[_Block]:
    matrix = tuple(
        (row["objective"], row["bloom_label"], row["activities_or_tiers"], row["assessment_criteria"])
        for row in build_bloom_matrix(plan)
    )
    rubric = tuple(
        (row["level"], row["bloom_range"], row["criteria"], row["next_step"]) for row in build_bloom_rubric(plan)
    )
    return [
        _heading("1. Ma trận mục tiêu × Thang đo Bloom (2001)", 2),
        _Table(("Mục tiêu", "Mức nhận thức", "Hoạt động / Mức phân hóa", "Tiêu chí đạt"), matrix, (36, 18, 24, 22)),
        _text(BLOOM_MOET_NOTE, "i"),
        _heading("2. Rubric đánh giá nhanh theo 3 mức", 2),
        _Table(("Mức độ", "Bậc Bloom", "Tiêu chí đánh giá", "Định hướng tiếp theo"), rubric, (20, 18, 36, 26)),
    ]


def _teacher_blocks(
    plan: LessonPlan,
    lookup: Mapping[str, TextbookChunk],
    plots: Sequence[tuple[str, Path | str | bytes]],
) -> list[_Block]:
    title = _clean_display_title(plan.title)
    topic = _decapitalize(title)
    chapter_line, lesson_line = _lesson_heading(plan)
    source_ids = _collect_source_chunk_ids(plan)
    pages = _resolve_citation_page_map(plan, lookup) if source_ids else {}
    profile = plan.profile
    status = REVIEW_STATUS_LABELS.get(plan.review_status, plan.review_status)

    blocks: list[_Block] = [
        _Letterhead(
            left=(
                _text("TRƯỜNG THPT ..............................", "b"),
                _text("TỔ: TOÁN - TIN", "b"),
                _text("Họ và tên giáo viên: ........................", "i"),
            ),
            right=(
                _text("CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM", "b", center=True),
                _text("Độc lập - Tự do - Hạnh phúc", "bu", center=True),
            ),
        ),
        _text("KẾ HOẠCH BÀI DẠY", "b", center=True),
        *([_text(chapter_line, "b", center=True)] if chapter_line else []),
        _text(lesson_line, "b", center=True),
        _text(
            "Môn học/Hoạt động giáo dục: Toán học; Lớp: 10 (Bộ sách Kết nối tri thức với cuộc sống)", "i", center=True
        ),
        _text(f"Thời gian thực hiện: {_period_text(plan)}", "i", center=True),
    ]

    extras: list[tuple[str, list[_Block]]] = [
        ("ĐÁP ÁN DÀNH CHO GIÁO VIÊN", _answer_key_blocks(plan, plots)),
        ("KIỂM TRA, ĐÁNH GIÁ THEO THANG ĐO BLOOM", _bloom_blocks(plan)),
    ]
    if plan.pivot_rules:
        extras.append(
            (
                "PHƯƠNG ÁN ĐIỀU CHỈNH KHI LÊN LỚP (LIVE PIVOT)",
                [_text(f"- {rule}", indent=1) for rule in plan.pivot_rules],
            )
        )
    sources: list[_Block] = [
        _heading("1. Danh mục nguồn trích dẫn SGK", 2),
        _text(f"Bài học: {title} · {_resolve_source_display(plan, lookup)} · Phiên bản giáo án v{plan.version}"),
    ]
    if source_ids:
        rows = tuple(_describe_source_chunk(cid, lookup, pages) for cid in source_ids)
        sources.append(_Table(("Mã nguồn", "Vị trí học liệu", "Trang in SGK"), rows, (25, 55, 20)))
    sources.append(_heading(f"2. Tình trạng kiểm chứng: {status}", 2))
    sources.extend(_text(f"- {line}", indent=1) for line in _status_banner_lines(plan))
    extras.append(("NGUỒN SGK VÀ TÌNH TRẠNG KIỂM CHỨNG", sources))

    if plan.review_status != "VERIFIED" or plan.warnings:
        section = _ROMAN[4 + len(extras) - 1]
        blocks.append(_text(f"Tình trạng bản soạn: {status} (xem mục {section})", "i", center=True))

    # I. Objectives
    blocks += [
        _heading("I. MỤC TIÊU"),
        _heading("1. Về kiến thức (Tích hợp thang đo nhận thức Bloom):", 2),
        *_knowledge_blocks(plan),
        _heading("2. Về năng lực:", 2),
        _labelled(
            "- Năng lực tư duy và lập luận toán học",
            f"So sánh, phân tích và giải thích được từng bước làm trong các nhiệm vụ về {topic}.",
        ),
        _labelled(
            "- Năng lực giao tiếp toán học",
            "Sử dụng đúng thuật ngữ, kí hiệu toán học khi trình bày lời giải, thảo luận nhóm và báo cáo kết quả.",
        ),
        _labelled(
            "- Năng lực giải quyết vấn đề toán học",
            "Lựa chọn được cách giải phù hợp cho nhiệm vụ của mức mình được giao và kiểm tra lại kết quả.",
        ),
        _heading("3. Về phẩm chất:", 2),
        _labelled("- Chăm chỉ", "Tự giác, tích cực hoàn thành phiếu học tập."),
        _labelled("- Trách nhiệm", "Hợp tác, chia sẻ công việc trong nhóm và báo cáo trung thực kết quả."),
    ]

    # II. Equipment and materials; the class profile is an addition to the sample
    equipment = [_decapitalize(item) for item in profile.effective_equipment or ["Bảng lớp"]]
    exit_ticket = ", phiếu kiểm tra nhanh" if plan.exit_ticket else ""
    gaps = "; ".join(_decapitalize(gap) for gap in profile.effective_learning_gaps or [])
    blocks += [
        _heading("II. THIẾT BỊ DẠY HỌC VÀ HỌC LIỆU"),
        _labelled(
            "- Giáo viên",
            f"SGK Toán 10 KNTT, kế hoạch bài dạy, {', '.join(equipment)}, phiếu học tập 3 mức{exit_ticket}.",
        ),
        _labelled("- Học sinh", "SGK, vở ghi, dụng cụ học tập, máy tính cầm tay" + (f"; phần còn yếu cần ôn: {gaps}." if gaps else ".")),
        _labelled(
            "- Đặc điểm lớp học",
            f"{profile.class_size} học sinh, dạy phân hóa theo 3 mức: A – Hỗ trợ: {profile.support_pct}%; "
            f"B – Tiêu chuẩn: {profile.standard_pct}%; C – Mở rộng: {profile.extension_pct}%.",
        ),
    ]

    # III. Activities, each with a) – d)
    objectives = _objective_texts(plan)
    blocks.append(_heading("III. TIẾN TRÌNH DẠY HỌC"))
    for number, activity in enumerate(plan.activities, start=1):
        textbook_pages = _textbook_pages(activity.source_chunk_ids, lookup, pages)
        blocks += _activity_blocks(plan, number, activity, objectives, textbook_pages)
    total = sum(activity.minutes for activity in plan.activities)
    blocks.append(
        _text(
            f"Phân bổ thời gian: {total} phút hoạt động + {plan.buffer_min} phút dự phòng"
            f" / {profile.duration_min} phút của tiết học.",
            "i",
        )
    )

    # IV. Worksheets
    worksheets = _worksheet_boxes(plan, for_student=False)
    if worksheets or plan.exit_ticket:
        blocks.append(_heading("IV. HỒ SƠ DẠY HỌC (PHIẾU HỌC TẬP)"))
        blocks += worksheets
        if plan.exit_ticket:
            blocks.append(_exit_ticket_box(plan, for_student=False))

    # Extra sections beyond the sample; the answer key starts on its own page
    for idx, (section_title, content) in enumerate(extras):
        blocks.append(_heading(f"{_ROMAN[4 + idx]}. {section_title}", page_break=idx == 0))
        blocks += content
    return blocks


def _plan_blocks(
    plan: LessonPlan,
    *,
    include_answers: bool,
    lookup: Mapping[str, TextbookChunk],
    plots: Sequence[tuple[str, Path | str | bytes]],
) -> list[_Block]:
    if include_answers:
        return _teacher_blocks(plan, lookup, plots)
    return [*_student_blocks(plan), *(_Picture(caption, png) for caption, png in plots)]


# ---------------------------------------------------------------------------
# DOCX Exporter (P0 — Teacher Edition & Student Worksheet)
# ---------------------------------------------------------------------------

_PAGE_MARGINS_CM = {"top_margin": 2.0, "bottom_margin": 2.0, "left_margin": 2.3, "right_margin": 2.0}
_TEXT_WIDTH_CM = 21.0 - 2.3 - 2.0
_INDENT_CM = 0.5


def _set_table_borders(table) -> None:
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        element = OxmlElement(f"w:{edge}")
        for name, value in (("val", "single"), ("sz", "4"), ("space", "0"), ("color", "000000")):
            element.set(qn(f"w:{name}"), value)
        borders.append(element)
    table._tbl.tblPr.append(borders)


def _configure_document_styles(doc: Document) -> None:
    for section in doc.sections:
        section.page_width, section.page_height = Cm(21.0), Cm(29.7)
        for name, value in _PAGE_MARGINS_CM.items():
            setattr(section, name, Cm(value))
    for style_name in ("Normal", "Heading 1", "Heading 2"):
        style = doc.styles[style_name]
        style.font.size = Pt(13)
        style.font.color.rgb = RGBColor(0, 0, 0)
        # Drop the template's theme fonts, which Word prefers over an explicit font name.
        rpr = style.element.get_or_add_rPr()
        for old in rpr.findall(qn("w:rFonts")):
            rpr.remove(old)
        rfonts = OxmlElement("w:rFonts")
        for attr in ("ascii", "hAnsi", "cs", "eastAsia"):
            rfonts.set(qn(f"w:{attr}"), "Times New Roman")
        rpr.insert(0, rfonts)
        style.paragraph_format.space_before = Pt(6 if style_name == "Heading 1" else 0)
        style.paragraph_format.space_after = Pt(4)
        style.paragraph_format.line_spacing = 1.1
        style.font.bold = style_name != "Normal"


def _fill_docx_paragraph(paragraph, para: _Para) -> None:
    for text, style in para.runs:
        first_new = len(paragraph.runs)
        _add_rich_runs(paragraph, text, bold="b" in style, italic="i" in style)
        if "u" in style:
            for run in paragraph.runs[first_new:]:
                run.underline = True
    if para.center:
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if para.indent:
        paragraph.paragraph_format.left_indent = Cm(_INDENT_CM * para.indent)
    if para.page_break:
        paragraph.paragraph_format.page_break_before = True
    if para.keep_next:
        paragraph.paragraph_format.keep_with_next = True


def _fill_docx_cell(cell, paras: Sequence[_Para], *, spacing_pt: float = 2) -> None:
    for idx, para in enumerate(paras):
        paragraph = cell.paragraphs[0] if idx == 0 else cell.add_paragraph()
        _fill_docx_paragraph(paragraph, para)
        paragraph.paragraph_format.space_after = Pt(spacing_pt)


def _add_docx_table(doc: Document, widths: Sequence[float], rows: int, *, borders: bool = True):
    table = doc.add_table(rows=rows, cols=len(widths))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    if borders:
        _set_table_borders(table)
    for column, percent in zip(table.columns, widths):
        for cell in column.cells:
            cell.width = Cm(_TEXT_WIDTH_CM * percent / 100)
    return table


def _set_docx_row_flag(row, name: str) -> None:
    row._tr.get_or_add_trPr().append(OxmlElement(f"w:{name}"))


def _add_docx_gap(doc: Document) -> None:
    """Separate tables, which Word would otherwise join into one."""
    gap = doc.add_paragraph()
    gap.paragraph_format.space_after = Pt(0)
    gap.paragraph_format.line_spacing = Pt(8)


def _draw_docx_block(doc: Document, block: _Block) -> None:
    if isinstance(block, _Para):
        style = f"Heading {block.heading}" if block.heading else None
        _fill_docx_paragraph(doc.add_paragraph(style=style), block)
    elif isinstance(block, _Letterhead):
        table = _add_docx_table(doc, (44, 56), 1, borders=False)
        _fill_docx_cell(table.cell(0, 0), block.left)
        _fill_docx_cell(table.cell(0, 1), block.right)
        for paragraph in table.cell(0, 1).paragraphs[:1]:
            for run in paragraph.runs:
                run.font.size = Pt(12)
        _add_docx_gap(doc)
    elif isinstance(block, _Table):
        table = _add_docx_table(doc, block.widths, len(block.rows) + 1)
        for cell, text in zip(table.rows[0].cells, block.header):
            _fill_docx_cell(cell, (_text(text, "b", center=True),))
        for row in table.rows:
            _set_docx_row_flag(row, "cantSplit")
        _set_docx_row_flag(table.rows[0], "tblHeader")
        for row, values in zip(table.rows[1:], block.rows):
            for cell, text in zip(row.cells, values):
                _fill_docx_cell(cell, (_text(text),))
        for run in (run for row in table.rows for cell in row.cells for p in cell.paragraphs for run in p.runs):
            run.font.size = Pt(12)
        _add_docx_gap(doc)
    elif isinstance(block, _Box):
        table = _add_docx_table(doc, (100,), 2)
        title = [
            _text(line, "b", center=True, page_break=block.page_break and idx == 0, keep_next=True)
            for idx, line in enumerate(block.title)
        ]
        _fill_docx_cell(table.cell(0, 0), title)
        _fill_docx_cell(table.cell(1, 0), block.body, spacing_pt=4)
        _set_docx_row_flag(table.rows[1], "cantSplit")
        _add_docx_gap(doc)
    else:
        source = io.BytesIO(block.png) if isinstance(block.png, (bytes, bytearray)) else str(block.png)
        picture = doc.add_paragraph()
        picture.alignment = WD_ALIGN_PARAGRAPH.CENTER
        picture.paragraph_format.keep_with_next = True
        picture.add_run().add_picture(source, width=Inches(4.6))
        _fill_docx_paragraph(doc.add_paragraph(), _text(block.caption, "i", center=True))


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
    plots = _resolve_plot_entries(
        plan, include_answers=include_answers, plot_images=plot_images, auto_render_plots=auto_render_plots
    )
    doc = Document()
    _configure_document_styles(doc)
    lookup = chunk_lookup if chunk_lookup is not None else load_chunk_lookup()
    for block in _plan_blocks(plan, include_answers=include_answers, lookup=lookup, plots=plots):
        _draw_docx_block(doc, block)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# PDF Exporter (P1 — PyMuPDF Story, Times New Roman or a free serif font with Vietnamese)
# ---------------------------------------------------------------------------

_PDF_FACES = {"regular": ("normal", "normal"), "bold": ("bold", "normal"), "italic": ("normal", "italic"), "bolditalic": ("bold", "italic")}
_PDF_FAMILIES = (("Times New Roman", 13.0), ("Liberation Serif", 13.0), ("DejaVu Serif", 11.0))
_PDF_MARGINS = (65, 57, -57, -57)
_MAX_LAYOUT_PASSES = 60
_ROW_PADDING = 9.0  # cell padding, paragraph margin and border of one table row, in points
_TOO_TALL_MESSAGE = "Có nội dung trong bảng dài hơn một trang nên không xuất được PDF. Hãy rút ngắn nội dung đó hoặc xuất DOCX."

_CMAP_ENTRY_RE = re.compile(r"^<([0-9A-Fa-f]{4})> (?:<([0-9A-Fa-f]{4})> )?<([0-9A-Fa-f]{4,})>$", re.MULTILINE)
_CMAP_TEMPLATE = """/CIDInit /ProcSet findresource begin
12 dict begin
begincmap
/CIDSystemInfo <</Registry(Adobe)/Ordering(UCS)/Supplement 0>> def
/CMapName /Adobe-Identity-UCS def
/CMapType 2 def
1 begincodespacerange
<0000> <FFFF>
endcodespacerange
%TABLE%
endcmap
CMapName currentdict /CMap defineresource pop
end
end
"""

_Break = tuple[int, int]  # (block number, table row); row 0 is the start of the block
_Placed = tuple[int, int, bool]  # (block number, table row, must stay with the text below)


@lru_cache(maxsize=1)
def _pdf_fonts() -> tuple[dict[str, str], float]:
    """Return font files and text size. DejaVu Serif ships with Matplotlib, so the last choice always exists."""
    for family, size in _PDF_FAMILIES:
        try:
            files = {
                face: font_manager.findfont(
                    font_manager.FontProperties(family=family, weight=weight, style=style),
                    fallback_to_default=False,
                    rebuild_if_missing=False,
                )
                for face, (weight, style) in _PDF_FACES.items()
            }
        except ValueError:
            continue
        return files, size
    raise RuntimeError("Matplotlib is missing its bundled DejaVu Serif font.")


@lru_cache(maxsize=4096)
def _needs_symbol_font(char: str) -> bool:
    """Tell whether the text font lacks this character (Times New Roman has no ∀, ∃, ∈, ⇒, …)."""
    return ord(char) > 0x7F and not _pdf_text_font().has_glyph(ord(char))


@lru_cache(maxsize=1)
def _pdf_text_font() -> pymupdf.Font:
    return pymupdf.Font(fontfile=_pdf_fonts()[0]["regular"])


def _html_esc(text: str | None) -> str:
    return html.escape(text or "", quote=True).replace("\n", "<br/>")


def _html_rich(text: str | None) -> str:
    parts: list[str] = []
    for kind, content in _tokenize_rich_math(text):
        escaped = "".join(
            f'<span class="sym">{_html_esc("".join(chars))}</span>' if symbol else _html_esc("".join(chars))
            for symbol, chars in groupby(content, key=_needs_symbol_font)
        )
        parts.append(f"<{kind}>{escaped}</{kind}>" if kind in ("sup", "sub") else escaped)
    return "".join(parts)


def _resolve_plot_entries(
    plan: LessonPlan,
    *,
    include_answers: bool,
    plot_images: Sequence[Path | str | bytes | tuple[str, Path | str | bytes]] | None,
    auto_render_plots: bool,
) -> list[tuple[str, Path | str | bytes]]:
    if plot_images is not None:
        return [
            (item[0], item[1]) if isinstance(item, tuple) else (f"Hình {idx}", item)
            for idx, item in enumerate(plot_images, start=1)
        ]
    if include_answers and auto_render_plots:
        return list(render_plan_plot_images(plan))
    return []


def _html_para(para: _Para, element_id: str) -> str:
    """Draw a paragraph; the ID lets ``_layout_pdf`` see on which page it landed."""
    inner = ""
    for text, style in para.runs:
        piece = _html_rich(text)
        for tag in style:
            piece = f"<{tag}>{piece}</{tag}>"
        inner += piece
    classes = [f"i{para.indent}"]
    if para.center:
        classes.append("center")
    if para.heading == 1:
        classes.append("section")
    if para.page_break:
        classes.append("pb")
    return f'<p id="{element_id}" class="{" ".join(classes)}">{inner}</p>'


def _html_block(block: _Block, index: int, breaks: Collection[_Break]) -> str:
    """Draw one block. IDs read ``b<block>-<row>``; "-keep" marks lines that must stay with the text below."""
    body, keep = f"b{index}-0", f"b{index}-0-keep"
    new_page = (index, 0) in breaks
    if isinstance(block, _Para):
        return _html_para(replace(block, page_break=block.page_break or new_page), keep if block.keep_next else body)
    if isinstance(block, _Letterhead):
        left, right = ("".join(_html_para(para, body) for para in side) for side in (block.left, block.right))
        return f'<table class="letterhead"><tr><td width="44%">{left}</td><td width="56%">{right}</td></tr></table>'
    if isinstance(block, _Picture):
        picture = f'<p id="{body}" class="center"><img src="plot_{index}.png" width="340"/></p>'
        return picture + _html_para(_text(block.caption, "i", center=True), body)
    # A block that crosses pages is drawn as one piece per page, so that each piece has all its borders.
    if isinstance(block, _Box):
        title = "".join(_html_para(_text(line, "b", center=True), keep) for line in block.title)
        pieces = [f'<div class="title">{title}</div>']
        for number, para in enumerate(block.body, start=1):
            if (index, number) in breaks:
                pieces.append("")
            pieces[-1] += _html_para(para, f"b{index}-{number}")
        return "".join(
            f'<div class="box{" pb" if number or new_page or block.page_break else ""}">{piece}</div>'
            for number, piece in enumerate(pieces)
        )

    head = "".join(
        f'<th width="{width}%">{_html_para(_text(text, center=True), keep)}</th>'
        for text, width in zip(block.header, block.widths)
    )
    pieces = [f"<tr>{head}</tr>"]
    for number, row in enumerate(block.rows, start=1):
        if (index, number) in breaks:
            pieces.append(f"<tr>{head}</tr>")
        pieces[-1] += f"<tr>{''.join(f'<td>{_html_para(_text(text), f"b{index}-{number}")}</td>' for text in row)}</tr>"
    return "".join(
        f'<div class="pb"><table>{piece}</table></div>' if number or new_page else f"<table>{piece}</table>"
        for number, piece in enumerate(pieces)
    )


def _build_pdf_html(blocks: Sequence[_Block], breaks: Collection[_Break]) -> str:
    size = _pdf_fonts()[1]
    faces = "\n".join(
        f"@font-face {{ font-family: 'Serif VN'; src: url('{face}.ttf'); font-weight: {weight}; font-style: {style}; }}"
        for face, (weight, style) in _PDF_FACES.items()
    )
    css = f"""
{faces}
@font-face {{ font-family: 'Math'; src: url('STIXGeneral.ttf'); font-weight: normal; }}
@font-face {{ font-family: 'Math'; src: url('STIXGeneralBol.ttf'); font-weight: bold; }}
body {{ font-family: 'Serif VN', serif; font-size: {size}pt; line-height: 1.25; color: #000000; margin: 0; }}
p {{ margin: 0 0 4pt 0; }}
sup, sub {{ font-size: 70%; }}
.sym {{ font-family: 'Math'; }}
.i1 {{ margin-left: 14pt; }}
.i2 {{ margin-left: 28pt; }}
.center {{ text-align: center; }}
.section {{ margin-top: 6pt; }}
.pb {{ page-break-before: always; }}
table {{ width: 100%; border-collapse: collapse; margin: 3pt 0 8pt 0; }}
th, td {{ border: 0.5pt solid #000000; padding: 3pt 5pt; text-align: left; vertical-align: top; font-size: {size - 1}pt; }}
th {{ text-align: center; font-weight: bold; }}
.box {{ border: 0.5pt solid #000000; margin: 3pt 0 8pt 0; padding: 3pt 6pt 0 6pt; }}
.box p {{ margin-bottom: 3pt; }}
.title {{ border-bottom: 0.5pt solid #000000; margin: 0 -6pt 3pt -6pt; }}
.letterhead td {{ border: none; padding: 0; }}
"""
    body = "".join(_html_block(block, idx, breaks) for idx, block in enumerate(blocks))
    return f"<!doctype html><html><head><meta charset='utf-8'><style>{css}</style></head><body>{body}</body></html>"


@dataclass
class _Layout:
    """What MuPDF did with one version of the document."""

    pdf: bytes = b""
    pages: list[list[_Placed]] = field(default_factory=list)
    finished: Counter[_Break] = field(default_factory=Counter)  # paragraphs that end above the page edge
    heights: dict[_Break, float] = field(default_factory=dict)
    complete: bool = False


def _paragraph_counts(block: _Block) -> list[int]:
    """Count the non-empty paragraphs of a block, one number for its start and one for each table row."""
    if isinstance(block, _Para):
        rows = [[_plain(block)]]
    elif isinstance(block, _Box):
        rows = [list(block.title), *([_plain(para)] for para in block.body)]
    elif isinstance(block, _Table):
        rows = [list(block.header), *(list(row) for row in block.rows)]
    else:
        return []
    return [sum(1 for text in row if text.strip()) for row in rows]


def _plain(para: _Para) -> str:
    return "".join(text for text, _ in para.runs)


def _find_page_break(blocks: Sequence[_Block], layout: _Layout, breaks: Collection[_Break]) -> _Break | None:
    """Return the first place that needs an explicit page break, or None when the layout is good.

    MuPDF may leave a heading alone at the bottom of a page, and it sometimes puts text below the page edge, where
    nobody can see it. Every paragraph is therefore checked, and whatever is cut off starts a new page instead.
    """

    def start_of(index: int) -> _Break:
        while index > 0 and isinstance(previous := blocks[index - 1], _Para) and previous.keep_next:
            index -= 1
        return index, 0

    def split_at(index: int, row: int) -> _Break:
        block, start = blocks[index], start_of(index)
        # A worksheet first tries to stay whole by starting on a new page.
        whole = isinstance(block, _Box) and not block.page_break and start not in breaks and start != (0, 0)
        return start if row < 2 or whole else (index, row)

    found: list[_Break] = []
    for above, below in zip(layout.pages, layout.pages[1:]):
        if not above or not below:
            continue
        index, _, keep = above[-1]
        next_index, next_row, next_keep = below[0]
        if keep:
            wanted = start_of(index)
        elif next_row >= 2 and not next_keep:
            wanted = split_at(next_index, next_row)
        else:
            continue
        if wanted not in breaks and wanted != (0, 0):
            found.append(wanted)
            break

    for index, block in enumerate(blocks):
        for row, count in enumerate(_paragraph_counts(block)):
            if layout.finished[index, row] < count:
                wanted = split_at(index, row)
                if wanted in breaks:
                    # MuPDF ignores a break when the page above is exactly full, so move one more item down.
                    wanted = split_at(index, row - 1) if row >= 3 else start_of(max(wanted[0] - 1, 0))
                if wanted in breaks or wanted == (0, 0):
                    raise ValueError(_TOO_TALL_MESSAGE)
                return min([*found, wanted])
    return found[0] if found else None


def _split_long_table(block: _Block, start: _Break, heights: Mapping[_Break, float]) -> set[_Break]:
    """Break a table that starts on a new page wherever the next page begins: MuPDF hangs on longer tables."""
    if not isinstance(block, _Table):
        return set()
    page_height = pymupdf.paper_rect("a4").height + _PDF_MARGINS[3] - _PDF_MARGINS[1] - 20
    index, first_row = start
    head = used = heights.get((index, 0), 0.0) + _ROW_PADDING
    splits: set[_Break] = set()
    for number in range(max(first_row, 1), len(block.rows) + 1):
        height = heights.get((index, number), 0.0) + _ROW_PADDING
        if used + height > page_height and used > head:
            splits.add((index, number))
            used = head
        used += height
    return splits


def _layout_pdf(
    blocks: Sequence[_Block], archive: pymupdf.Archive, breaks: Collection[_Break]
) -> _Layout:
    """Draw the PDF once and record where everything landed."""
    story = pymupdf.Story(html=_build_pdf_html(blocks, breaks), archive=archive)
    buffer = io.BytesIO()
    writer = pymupdf.DocumentWriter(buffer)
    rect = pymupdf.paper_rect("a4")
    area = rect + _PDF_MARGINS
    layout = _Layout()
    empty_pages = 0
    more = 1
    while more and empty_pages <= 5:  # MuPDF can add empty pages forever at a table row that does not fit
        placed: list[_Placed] = []

        def record(position) -> None:
            index, row, *keep = position.id[1:].split("-")
            key = (int(index), int(row))
            _, top, _, bottom = position.rect
            layout.heights[key] = max(layout.heights.get(key, 0.0), bottom - top)
            if top < area.y1:
                placed.append((*key, bool(keep)))
            if position.open_close & 2 and bottom <= area.y1 + 1:
                layout.finished[key] += 1

        device = writer.begin_page(rect)
        more, _ = story.place(area)
        story.element_positions(record)
        story.draw(device)
        writer.end_page()
        layout.pages.append(placed)
        empty_pages = 0 if placed else empty_pages + 1
    writer.close()
    layout.pdf, layout.complete = buffer.getvalue(), not more
    return layout


def _repair_text_layer(doc: pymupdf.Document, characters: Collection[str]) -> None:
    """Make copied and searched text use the characters that were written.

    Fonts often draw two characters with one glyph (a space and a no-break space, for example), and MuPDF may
    record the wrong one. ``characters`` lists everything that appears in the document.
    """
    ttf_dir = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
    files = [*_pdf_fonts()[0].values(), ttf_dir / "STIXGeneral.ttf", ttf_dir / "STIXGeneralBol.ttf"]
    fonts = {font.name: font for font in (pymupdf.Font(fontfile=str(path)) for path in files)}
    done: set[int] = set()
    for page in doc:
        for xref, _, _, name, *_ in page.get_fonts():
            font = fonts.get(name.split("+")[-1])
            kind, value = doc.xref_get_key(xref, "ToUnicode")
            if font is None or kind != "xref" or (target := int(value.split()[0])) in done:
                continue
            done.add(target)
            # Keep MuPDF's entries for glyphs that shaping made, such as the "fi" ligature.
            glyphs: dict[int, str] = {}
            for first, last, code in _CMAP_ENTRY_RE.findall(doc.xref_stream(target).decode("latin-1")):
                for offset in range(int(last or first, 16) - int(first, 16) + 1):
                    glyphs[int(first, 16) + offset] = f"{int(code, 16) + offset:0{len(code)}x}"
            # When two characters of the document share a glyph, the smaller code is the ordinary one.
            for char in sorted(characters, reverse=True):
                if glyph := font.has_glyph(ord(char)):
                    glyphs[glyph] = char.encode("utf-16-be").hex()
            lines = [f"<{glyph:04x}> <{code}>" for glyph, code in sorted(glyphs.items())]
            groups = [lines[start : start + 100] for start in range(0, len(lines), 100)]
            table = "\n".join(f"{len(group)} beginbfchar\n" + "\n".join(group) + "\nendbfchar" for group in groups)
            doc.update_stream(target, _CMAP_TEMPLATE.replace("%TABLE%", table).encode("ascii"))


def _render_pdf(blocks: Sequence[_Block]) -> bytes:
    archive = pymupdf.Archive(os.path.join(matplotlib.get_data_path(), "fonts", "ttf"))
    for face, path in _pdf_fonts()[0].items():
        archive.add(Path(path).read_bytes(), f"{face}.ttf")
    for idx, block in enumerate(blocks):
        if isinstance(block, _Picture):
            raw = bytes(block.png) if isinstance(block.png, (bytes, bytearray)) else Path(block.png).read_bytes()
            archive.add(raw, f"plot_{idx}.png")

    breaks: set[_Break] = set()
    for _ in range(_MAX_LAYOUT_PASSES):
        layout = _layout_pdf(blocks, archive, breaks)
        wanted = _find_page_break(blocks, layout, breaks)
        if wanted is None:
            if not layout.complete:
                raise ValueError(_TOO_TALL_MESSAGE)
            break
        # Each break moves everything below it, so later breaks have to be found again.
        breaks = {item for item in breaks if item < wanted} | {wanted}
        breaks |= _split_long_table(blocks[wanted[0]], wanted, layout.heights)
    else:
        raise ValueError(_TOO_TALL_MESSAGE)

    doc = pymupdf.open(stream=layout.pdf, filetype="pdf")
    try:
        text = html.unescape(_build_pdf_html(blocks, breaks))
        # MuPDF joins a letter and its accent into one glyph when the font has it, e.g. ā.
        _repair_text_layer(doc, {*text, *unicodedata.normalize("NFC", text)})
        doc.subset_fonts()
        return doc.tobytes(garbage=4, deflate=True)
    finally:
        doc.close()


def export_pdf(
    plan: LessonPlan,
    *,
    include_answers: bool = True,
    chunk_lookup: Mapping[str, TextbookChunk] | None = None,
    plot_images: Sequence[Path | str | bytes | tuple[str, Path | str | bytes]] | None = None,
    auto_render_plots: bool = True,
) -> bytes:
    """Export ``LessonPlan`` to an A4 PDF with the same blocks as the DOCX edition."""
    if not include_answers:
        plan = student_safe_plan(plan)
    lookup = chunk_lookup if chunk_lookup is not None else load_chunk_lookup()
    plots = _resolve_plot_entries(
        plan, include_answers=include_answers, plot_images=plot_images, auto_render_plots=auto_render_plots
    )
    return _render_pdf(_plan_blocks(plan, include_answers=include_answers, lookup=lookup, plots=plots))
