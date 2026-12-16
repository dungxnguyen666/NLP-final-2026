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

from .plotter import render_plot
from .schemas import (
    Activity,
    ExportFormat,
    FiniteSetSpec,
    LessonPlan,
    LinearInequalityPointSpec,
    MathVerificationSpec,
    QuadraticRootsSpec,
    QuadraticVertexSpec,
    SampleStatsSpec,
    TextbookChunk,
    TierName,
    TierTask,
    _parse_rational,
)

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
    "VERIFIED": "ĐÃ KIỂM CHỨNG",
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
_VOLUME_1_LESSONS = frozenset({"B01", "B02", "B03", "B04", "B12", "B13", "B14", "C01_REV", "C02_REV", "C05_REV"})
_VOLUME_2_LESSONS = frozenset(
    {"B15", "B16", "B17", "B18", "B23", "B24", "B25", "B26", "B27", "C06_REV", "C08_REV", "C09_REV"}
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
    return ordered


def _describe_source_chunk(
    chunk_id: str,
    chunk_lookup: Mapping[str, TextbookChunk],
) -> tuple[str, str, str]:
    """Return ``(chunk_id, location_label, page_label)`` strictly from metadata."""
    chunk = chunk_lookup.get(chunk_id)
    if chunk is not None:
        kind = BLOCK_TYPE_LABELS.get(chunk.block_type, chunk.block_type)
        location = f"Tập {chunk.volume} · Chương {chunk.chapter} · {chunk.lesson_id} ({kind})"
        page = f"Trang {chunk.printed_page}" if chunk.printed_page is not None else "Chưa rõ trang"
        return chunk_id, location, page

    match = _CHUNK_ID_PARSE_RE.match(chunk_id)
    if match:
        location = f"Tập {match.group('vol')} · {match.group('lesson')}"
        return chunk_id, location, "Theo mục lục SGK"
    return chunk_id, "Nguồn SGK Toán 10 KNTT", "—"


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
    include_answers: bool = True,
) -> bytes | str:
    """Export a validated LessonPlan into Markdown, DOCX, or PDF without calling an LLM."""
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
        if plan.review_status == "NEEDS_REVIEW" or plan.warnings:
            lines.extend(["", "> **Cảnh báo rà soát:**"])
            if plan.warnings:
                lines.extend(f"> - {warning}" for warning in plan.warnings)
            else:
                lines.append("> - Giáo án cần giáo viên rà soát lại trước khi sử dụng trên lớp.")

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

    lines.extend(["", "## Phiếu phân hóa"])
    if has_tiers:
        for tier in TIER_ORDER:
            items = grouped_tiers[tier]
            if not items:
                continue
            code, label = TIER_LABELS[tier]
            lines.extend(["", f"### Mức {code} — {label}"])
            for act, task in items:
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

    if include_answers and plan.pivot_rules:
        lines.extend(["", "## Phương án điều phối linh hoạt (Live Pivot)", ""])
        lines.extend(f"- {rule}" for rule in plan.pivot_rules)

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

        source_ids = _collect_source_chunk_ids(plan)
        if source_ids:
            lines.extend(["", "## Danh mục nguồn SGK", ""])
            for cid in source_ids:
                _, location, page = _describe_source_chunk(cid, lookup)
                lines.append(f"- `{cid}` — {location} ({page})")

    lines.append("")
    return "\n".join(lines)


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
        lp = cell.add_paragraph(f"• {line}")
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
        p_cap = doc.add_paragraph(caption)
        p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if p_cap.runs:
            p_cap.runs[0].italic = True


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
) -> None:
    if add_page_break_before:
        doc.add_page_break()

    code, label = TIER_LABELS[tier]
    header = doc.add_heading(f"PHIẾU HỌC TẬP — MỨC {code} ({label.upper()})", level=1)
    header.alignment = WD_ALIGN_PARAGRAPH.CENTER

    sub = doc.add_paragraph(f"Bài học: {plan.title} · {plan.source}")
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
        core_p.add_run(plan.shared_core_task)

    for idx, (activity, task) in enumerate(items, start=1):
        doc.add_heading(f"Nhiệm vụ {idx}: {activity.title}", level=3)
        if activity.shared_core and activity.shared_core != plan.shared_core_task:
            p_sc = doc.add_paragraph()
            r_sc = p_sc.add_run("Yêu cầu chung của lớp: ")
            r_sc.bold = True
            p_sc.add_run(activity.shared_core)

        p_task = doc.add_paragraph()
        r_task = p_task.add_run("Đề bài: ")
        r_task.bold = True
        p_task.add_run(task.task)

        if task.hints:
            p_h = doc.add_paragraph()
            p_h.add_run("Gợi ý thực hiện:").bold = True
            for hint in task.hints:
                doc.add_paragraph(hint, style="List Bullet")

        if for_student:
            p_work = doc.add_paragraph()
            p_work.add_run("Phần trình bày bài làm của học sinh:").bold = True
            for _ in range(4):
                doc.add_paragraph("....................................................................................................................................")
        elif task.expected_product:
            p_prod = doc.add_paragraph()
            p_prod.add_run("Sản phẩm dự kiến: ").bold = True
            p_prod.add_run(task.expected_product)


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
        doc.add_paragraph(entry)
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
        _add_plot_images(doc, resolved_plots)
        buffer = io.BytesIO()
        doc.save(buffer)
        return buffer.getvalue()

    # Teacher Edition: Cover + Profile + Objectives + Progress Table + Pivot + 3-Tier Worksheets + Separate Answer Key + Citations
    title_h = doc.add_heading(f"KẾ HOẠCH BÀI DẠY: {plan.title.upper()}", level=1)
    title_h.alignment = WD_ALIGN_PARAGRAPH.CENTER

    meta_p = doc.add_paragraph(f"{plan.source}  |  Phiên bản v{plan.version}")
    meta_p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    status_label = REVIEW_STATUS_LABELS.get(plan.review_status, plan.review_status)
    if plan.review_status == "NEEDS_REVIEW" or plan.warnings:
        warn_lines = list(plan.warnings) or [
            "Giáo án còn lỗi chặn sau số lượt sửa tối đa; giáo viên cần rà soát kỹ trước khi lên lớp."
        ]
        _add_banner_box(
            doc,
            f"TRẠNG THÁI KIỂM CHỨNG: {status_label}",
            warn_lines,
            fill_hex="FFF4E5",
        )
    else:
        _add_banner_box(
            doc,
            f"TRẠNG THÁI KIỂM CHỨNG: {status_label}",
            ["Đã kiểm tra cấu trúc, thời lượng và nguồn trích dẫn từ JSON giáo án chuẩn."],
            fill_hex="EDF4FC",
        )

    # Classroom profile summary table
    doc.add_heading("1. Thông tin lớp học & chuẩn bị", level=2)
    profile_rows = [
        ("Thời lượng tiết học", f"{plan.profile.duration_min} phút (đệm {plan.buffer_min} phút)"),
        ("Sĩ số lớp", f"{plan.profile.class_size} học sinh"),
        (
            "Phân hóa 3 nhóm",
            f"A — Hỗ trợ: {plan.profile.support_pct}% | B — Tiêu chuẩn: {plan.profile.standard_pct}% | C — Mở rộng: {plan.profile.extension_pct}%",
        ),
        (
            "Thiết bị dạy học",
            ", ".join(plan.profile.effective_equipment) if plan.profile.effective_equipment else "Bảng lớp",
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

    # Objectives
    doc.add_heading("2. Mục tiêu bài học", level=2)
    for objective in plan.objectives:
        doc.add_paragraph(objective, style="List Bullet")

    if plan.shared_core_task:
        doc.add_heading("3. Nhiệm vụ trọng tâm chung (Shared Core)", level=2)
        doc.add_paragraph(plan.shared_core_task)

    # Progress table
    doc.add_heading("4. Bảng tiến trình dạy học", level=2)
    prog_table = doc.add_table(rows=1, cols=4)
    prog_table.alignment = WD_TABLE_ALIGNMENT.CENTER
    _set_table_borders(prog_table)
    headers = (
        "Hoạt động & Thời gian",
        "Hoạt động của Giáo viên",
        "Hoạt động của Học sinh",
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
        c0.add_run(f"{act.title}\n({act.minutes} phút)")
        if act.objective_ids:
            row_cells[0].add_paragraph(f"Mục tiêu: {', '.join(act.objective_ids)}")
        if act.source_chunk_ids:
            row_cells[0].add_paragraph(f"Nguồn: {', '.join(act.source_chunk_ids)}")

        # Col 1: Teacher action (fallback to description)
        row_cells[1].paragraphs[0].text = act.teacher_action or act.description or "—"
        if act.teacher_action and act.description and act.description not in act.teacher_action:
            row_cells[1].add_paragraph(f"Mô tả chung: {act.description}")

        # Col 2: Student action
        row_cells[2].paragraphs[0].text = act.student_action or "Thực hiện nhiệm vụ theo hướng dẫn của giáo viên."

        # Col 3: Expected product
        row_cells[3].paragraphs[0].text = act.expected_product or "Hoàn thành bài làm / câu trả lời đúng trọng tâm."

    p_sum = doc.add_paragraph(
        f"Tổng thời lượng hoạt động: {total_minutes} phút + Đệm: {plan.buffer_min} phút "
        f"/ Ngân sách tiết học: {plan.profile.duration_min} phút."
    )
    if p_sum.runs:
        p_sum.runs[0].italic = True

    # Live Pivot rules
    if plan.pivot_rules:
        doc.add_heading("5. Phương án điều phối linh hoạt (Live Pivot)", level=2)
        for rule in plan.pivot_rules:
            doc.add_paragraph(rule, style="List Bullet")

    # Plot images (explicit caller override or auto-rendered from plotter.py for Teacher Edition)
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
            )
    else:
        _add_fallback_worksheet_pages(
            doc,
            plan,
            add_page_break_before=True,
            for_student=False,
        )

    # Separate Teacher Answer Key page
    doc.add_page_break()
    ans_h = doc.add_heading("ĐÁP ÁN DÀNH CHO GIÁO VIÊN", level=1)
    ans_h.alignment = WD_ALIGN_PARAGRAPH.CENTER

    if plan.answer:
        doc.add_heading("Đáp án trọng tâm chung", level=2)
        doc.add_paragraph(plan.answer)

    if has_tiers:
        for tier in TIER_ORDER:
            items = grouped_tiers[tier]
            if not items:
                continue
            code, label = TIER_LABELS[tier]
            doc.add_heading(f"Đáp án mức {code} — {label}", level=2)
            for idx, (act, task) in enumerate(items, start=1):
                p_ans = doc.add_paragraph()
                p_ans.add_run(f"{idx}. [{act.title}] ").bold = True
                p_ans.add_run(task.answer)

    # Source citations table (mapped from metadata)
    source_ids = _collect_source_chunk_ids(plan)
    if source_ids:
        doc.add_heading("Danh mục nguồn trích dẫn SGK", level=2)
        src_table = doc.add_table(rows=1, cols=3)
        src_table.alignment = WD_TABLE_ALIGNMENT.CENTER
        _set_table_borders(src_table)
        for col_idx, text in enumerate(("Mã nguồn (chunk_id)", "Vị trí học liệu", "Trang in SGK")):
            cell = src_table.rows[0].cells[col_idx]
            _set_cell_shading(cell, "D9E2F3")
            cell.paragraphs[0].add_run(text).bold = True
        for cid in source_ids:
            cid_txt, loc_txt, page_txt = _describe_source_chunk(cid, lookup)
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
) -> str:
    code, label = TIER_LABELS[tier]
    cls = ' class="pb"' if page_break else ""
    parts: list[str] = [
        f"<div{cls}>",
        f'<h1 class="center">PHIẾU HỌC TẬP — MỨC {_html_esc(code)} ({_html_esc(label.upper())})</h1>',
        f'<p class="center muted">Bài học: {_html_esc(plan.title)} · {_html_esc(plan.source)}</p>',
    ]
    if for_student:
        parts.append(
            '<p class="student-line">Họ và tên học sinh: .................................................... &nbsp;&nbsp; Lớp: ...............</p>'
        )
    if plan.shared_core_task:
        parts.append(f'<p><b>Nhiệm vụ trọng tâm chung:</b> {_html_esc(plan.shared_core_task)}</p>')

    for idx, (activity, task) in enumerate(items, start=1):
        parts.append(f"<h3>Nhiệm vụ {idx}: {_html_esc(activity.title)}</h3>")
        if activity.shared_core and activity.shared_core != plan.shared_core_task:
            parts.append(f'<p><b>Yêu cầu chung của lớp:</b> {_html_esc(activity.shared_core)}</p>')
        parts.append(f'<p><b>Đề bài:</b> {_html_esc(task.task)}</p>')
        if task.hints:
            parts.append("<p><b>Gợi ý thực hiện:</b></p><ul>")
            parts.extend(f"<li>{_html_esc(hint)}</li>" for hint in task.hints)
            parts.append("</ul>")
        if for_student:
            parts.append("<p><b>Phần trình bày bài làm của học sinh:</b></p>")
            parts.extend(
                '<p class="write-line">....................................................................................................................................</p>'
                for _ in range(4)
            )
        elif task.expected_product:
            parts.append(f'<p><b>Sản phẩm dự kiến:</b> {_html_esc(task.expected_product)}</p>')

    parts.append("</div>")
    return "\n".join(parts)


def _build_pdf_html(
    plan: LessonPlan,
    *,
    include_answers: bool,
    lookup: Mapping[str, TextbookChunk],
    plot_entries: Sequence[tuple[str, bytes]],
) -> str:
    grouped_tiers = _collect_tiered_tasks(plan)
    has_tiers = _has_structured_tiers(grouped_tiers)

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
                body_parts.append(f'<p class="center muted">Bài học: {_html_esc(plan.title)} · {_html_esc(plan.source)}</p>')
                body_parts.append(
                    '<p class="student-line">Họ và tên học sinh: .................................................... &nbsp;&nbsp; Lớp: ...............</p>'
                )
                body_parts.append(f"<p>{_html_esc(entry)}</p>")
                body_parts.append("<p><b>Phần trình bày bài làm của học sinh:</b></p>")
                body_parts.extend(
                    '<p class="write-line">....................................................................................................................................</p>'
                    for _ in range(4)
                )
                body_parts.append("</div>")
    else:
        status_label = REVIEW_STATUS_LABELS.get(plan.review_status, plan.review_status)
        is_warn = plan.review_status == "NEEDS_REVIEW" or bool(plan.warnings)
        banner_cls = "banner warn" if is_warn else "banner ok"
        banner_lines = (
            list(plan.warnings)
            or ["Giáo án còn lỗi chặn sau số lượt sửa tối đa; giáo viên cần rà soát kỹ trước khi lên lớp."]
            if is_warn
            else ["Đã kiểm tra cấu trúc, thời lượng và nguồn trích dẫn từ JSON giáo án chuẩn."]
        )

        body_parts.append(f'<h1 class="center">KẾ HOẠCH BÀI DẠY: {_html_esc(plan.title.upper())}</h1>')
        body_parts.append(
            f'<p class="center muted">{_html_esc(plan.source)} &nbsp;|&nbsp; Phiên bản v{plan.version}</p>'
        )
        body_parts.append(f'<div class="{banner_cls}"><b>TRẠNG THÁI KIỂM CHỨNG: {_html_esc(status_label)}</b><ul>')
        body_parts.extend(f"<li>{_html_esc(line)}</li>" for line in banner_lines)
        body_parts.append("</ul></div>")

        # 1. Profile table
        body_parts.append("<h2>1. Thông tin lớp học &amp; chuẩn bị</h2>")
        profile_rows = [
            ("Thời lượng tiết học", f"{plan.profile.duration_min} phút (đệm {plan.buffer_min} phút)"),
            ("Sĩ số lớp", f"{plan.profile.class_size} học sinh"),
            (
                "Phân hóa 3 nhóm",
                f"A — Hỗ trợ: {plan.profile.support_pct}% | B — Tiêu chuẩn: {plan.profile.standard_pct}% | C — Mở rộng: {plan.profile.extension_pct}%",
            ),
            (
                "Thiết bị dạy học",
                ", ".join(plan.profile.effective_equipment) if plan.profile.effective_equipment else "Bảng lớp",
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

        # 2. Objectives & Shared Core
        body_parts.append("<h2>2. Mục tiêu bài học &amp; nhiệm vụ trọng tâm</h2><ul>")
        body_parts.extend(f"<li>{_html_esc(obj)}</li>" for obj in plan.objectives)
        body_parts.append("</ul>")
        if plan.shared_core_task:
            body_parts.append(f'<p><b>Nhiệm vụ trọng tâm chung (Shared Core):</b> {_html_esc(plan.shared_core_task)}</p>')

        # 3. 4-column Progress table
        body_parts.append("<h2>3. Tiến trình dạy học chi tiết</h2>")
        body_parts.append(
            "<table><thead><tr><th>Thời gian</th><th>Hoạt động của Giáo viên</th><th>Hoạt động của Học sinh</th><th>Sản phẩm dự kiến</th></tr></thead><tbody>"
        )
        for act in plan.activities:
            time_txt = f"{act.phase}\n{act.title}\n({act.minutes} phút)"
            gv_txt = act.teacher_action or act.description
            hs_txt = act.student_action or "Thực hiện nhiệm vụ học tập theo hướng dẫn của giáo viên."
            sp_txt = act.expected_product or "Hoàn thành phiếu học tập và thống nhất kết quả."
            body_parts.append(
                f"<tr><td><b>{_html_esc(time_txt)}</b></td><td>{_html_esc(gv_txt)}</td><td>{_html_esc(hs_txt)}</td><td>{_html_esc(sp_txt)}</td></tr>"
            )
        body_parts.append("</tbody></table>")

        # 4. Live Pivot rules
        if plan.pivot_rules:
            body_parts.append("<h2>4. Phương án điều phối linh hoạt (Live Pivot)</h2><ul>")
            body_parts.extend(f"<li>{_html_esc(rule)}</li>" for rule in plan.pivot_rules)
            body_parts.append("</ul>")

        # 5. Embedded plots (Teacher Edition)
        if plot_entries:
            body_parts.append("<h2>Hình vẽ / Đồ thị minh họa</h2>")
            for idx, (caption, _) in enumerate(plot_entries, start=1):
                body_parts.append(
                    f'<p class="center"><img src="plot_{idx}.png" width="380"/></p>'
                    f'<p class="center muted"><i>{_html_esc(caption)}</i></p>'
                )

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
                body_parts.append(f'<p class="center muted">Bài học: {_html_esc(plan.title)} · {_html_esc(plan.source)}</p>')
                body_parts.append(f"<p>{_html_esc(entry)}</p>")
                body_parts.append("</div>")

        # Separate Teacher Answer Key page
        body_parts.append('<div class="pb">')
        body_parts.append('<h1 class="center">ĐÁP ÁN DÀNH CHO GIÁO VIÊN</h1>')
        if plan.answer:
            body_parts.append(f"<h2>Đáp án trọng tâm chung</h2><p>{_html_esc(plan.answer)}</p>")
        if has_tiers:
            for tier in TIER_ORDER:
                items = grouped_tiers[tier]
                if not items:
                    continue
                code, label = TIER_LABELS[tier]
                body_parts.append(f"<h2>Đáp án mức {_html_esc(code)} — {_html_esc(label)}</h2>")
                for idx, (act, task) in enumerate(items, start=1):
                    body_parts.append(
                        f"<p><b>{idx}. [{_html_esc(act.title)}]</b> {_html_esc(task.answer)}</p>"
                    )

        source_ids = _collect_source_chunk_ids(plan)
        if source_ids:
            body_parts.append("<h2>Danh mục nguồn trích dẫn SGK</h2>")
            body_parts.append(
                "<table><thead><tr><th>Mã nguồn (chunk_id)</th><th>Vị trí học liệu</th><th>Trang in SGK</th></tr></thead><tbody>"
            )
            for cid in source_ids:
                cid_txt, loc_txt, page_txt = _describe_source_chunk(cid, lookup)
                body_parts.append(
                    f"<tr><td>{_html_esc(cid_txt)}</td><td>{_html_esc(loc_txt)}</td><td>{_html_esc(page_txt)}</td></tr>"
                )
            body_parts.append("</tbody></table>")
        body_parts.append("</div>")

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
.banner { padding: 7pt 10pt; margin: 8pt 0; border: 1px solid #7ea6d8; background: #edf4fc; }
.banner.warn { border-color: #d99b26; background: #fff4e5; }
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
    """Export ``LessonPlan`` to a compact A4 PDF (Vietnamese + math + embedded Teacher plots)."""
    lookup = chunk_lookup if chunk_lookup is not None else load_chunk_lookup()
    plot_entries = _resolve_plot_entries(
        plan,
        include_answers=include_answers,
        plot_images=plot_images,
        auto_render_plots=auto_render_plots,
    )
    html_doc = _build_pdf_html(
        plan,
        include_answers=include_answers,
        lookup=lookup,
        plot_entries=plot_entries,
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
