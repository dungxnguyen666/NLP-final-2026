"""Strict unit tests for TV4 DOCX and Markdown exporter (zero answer leakage & layout)."""

from __future__ import annotations

import io
import zipfile

import matplotlib
import pymupdf
import pytest
from docx import Document

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from backend import exporter  # noqa: E402
from backend.graph import build_demo_plan  # noqa: E402
from backend.schemas import (  # noqa: E402
    ClassroomProfile,
    CombinatoricsSpec,
    FiniteSetSpec,
    LessonPlan,
    LinearInequalityPointSpec,
    QuadraticVertexSpec,
    SampleStatsSpec,
    TierTask,
)
from tests.fixtures.mock_llm_client import FIXTURES_DIR  # noqa: E402


def _load_v4_plan() -> LessonPlan:
    return LessonPlan.model_validate_json(
        (FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8")
    )


def _extract_docx_all_text(raw_docx: bytes) -> tuple[Document, str, str]:
    """Open DOCX bytes and return (Document, visible_text, raw_document_xml)."""
    assert raw_docx.startswith(b"PK\x03\x04"), "DOCX output must be a valid OOXML ZIP archive."
    with zipfile.ZipFile(io.BytesIO(raw_docx), "r") as zf:
        raw_xml = zf.read("word/document.xml").decode("utf-8")
    doc = Document(io.BytesIO(raw_docx))
    parts: list[str] = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                parts.append(cell.text)
    return doc, "\n".join(parts), raw_xml


def _make_sample_png_bytes() -> bytes:
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.plot([0, 1, 2, 3, 4], [3, 0, -1, 0, 3])
    ax.set_title("y = x^2 - 4x + 3")
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=100)
    plt.close(fig)
    return buf.getvalue()


def test_teacher_docx_contains_full_structure_page_breaks_answers_and_citations():
    plan = _load_v4_plan()
    raw = exporter.export_plan(plan, fmt="docx", include_answers=True)
    assert isinstance(raw, bytes)

    doc, text, raw_xml = _extract_docx_all_text(raw)

    # Cover, profile, objectives, shared core
    assert "KẾ HOẠCH BÀI DẠY: HÀM SỐ BẬC HAI" in text
    assert "40 học sinh" in text
    assert "Hỗ trợ: 30%" in text
    assert plan.objectives[0] in text
    assert plan.shared_core_task in text

    # Progress table (4 columns) + teacher/student/product content
    assert any(len(table.columns) == 4 for table in doc.tables)
    assert plan.activities[0].teacher_action in text
    assert plan.activities[2].student_action in text
    assert plan.activities[3].expected_product in text

    # Live Pivot rules
    assert plan.pivot_rules[0] in text

    # 3 differentiated worksheet pages separated by page breaks
    assert "PHIẾU HỌC TẬP — MỨC A (HỖ TRỢ)" in text
    assert "PHIẾU HỌC TẬP — MỨC B (TIÊU CHUẨN)" in text
    assert "PHIẾU HỌC TẬP — MỨC C (MỞ RỘNG)" in text
    # At least 4 page breaks: 3 worksheets + 1 separate answer key page
    assert raw_xml.count('w:type="page"') >= 4

    # Separate Teacher Answer Key includes plan.answer AND every tier.answer
    assert "ĐÁP ÁN DÀNH CHO GIÁO VIÊN" in text
    assert plan.answer in text
    practice = next(act for act in plan.activities if act.id == "practice")
    for tier_task in practice.tiers:
        assert tier_task.answer in text

    # Citations table resolves printed pages from corpus metadata
    assert "Danh mục nguồn trích dẫn SGK" in text
    assert "T2_B16_THM01" in text
    assert "Trang " in text


def test_student_docx_strictly_prevents_any_answer_or_teacher_note_leakage():
    plan = _load_v4_plan()
    raw = exporter.export_plan(plan, fmt="docx", include_answers=False)
    assert isinstance(raw, bytes)

    _, text, raw_xml = _extract_docx_all_text(raw)
    lower_text = text.lower()
    lower_xml = raw_xml.lower()

    # All 3 tiers tasks and hints ARE present with page breaks between worksheets
    assert "PHIẾU HỌC TẬP — MỨC A (HỖ TRỢ)" in text
    assert "PHIẾU HỌC TẬP — MỨC B (TIÊU CHUẨN)" in text
    assert "PHIẾU HỌC TẬP — MỨC C (MỞ RỘNG)" in text
    assert raw_xml.count('w:type="page"') >= 2

    practice = next(act for act in plan.activities if act.id == "practice")
    for tier_task in practice.tiers:
        assert tier_task.task in text
        for hint in tier_task.hints:
            assert hint in text
        # STRICT: NO tier answer anywhere in visible text or raw XML
        assert tier_task.answer not in text
        assert tier_task.answer not in raw_xml

    # STRICT: NO overall answer, NO answer headings, NO verification payloads, NO teacher-only sections
    assert plan.answer not in text
    assert plan.answer not in raw_xml
    assert "đáp án" not in lower_text
    assert "đáp án" not in lower_xml
    assert "expected_roots" not in lower_xml
    assert "expected_x" not in lower_xml
    assert "live pivot" not in lower_text
    assert "bảng tiến trình" not in lower_text
    assert plan.pivot_rules[0] not in text


def test_needs_review_and_warnings_appear_in_teacher_docx_and_markdown():
    plan = _load_v4_plan().model_copy(
        update={
            "review_status": "NEEDS_REVIEW",
            "warnings": ["Cần rà soát lại thời lượng hoạt động luyện tập."],
        }
    )

    teacher_md = exporter.export_plan(plan, fmt="md", include_answers=True)
    assert isinstance(teacher_md, str)
    assert "CẦN GIÁO VIÊN RÀ SOÁT" in teacher_md
    assert "Cần rà soát lại thời lượng hoạt động luyện tập." in teacher_md

    raw_docx = exporter.export_plan(plan, fmt="docx", include_answers=True)
    assert isinstance(raw_docx, bytes)
    _, docx_text, _ = _extract_docx_all_text(raw_docx)
    assert "CẦN GIÁO VIÊN RÀ SOÁT" in docx_text
    assert "Cần rà soát lại thời lượng hoạt động luyện tập." in docx_text


def test_markdown_preserves_latex_and_hides_all_tier_answers_in_student_mode():
    plan = _load_v4_plan()
    # Inject LaTeX formula into shared_core_task and check it survives verbatim
    latex_formula = r"$y = x^2 - 4x + 3 = (x - 2)^2 - 1$"
    plan = plan.model_copy(update={"shared_core_task": f"Khảo sát {latex_formula}."})

    teacher_md = exporter.export_plan(plan, fmt="md", include_answers=True)
    student_md = exporter.export_plan(plan, fmt="md", include_answers=False)
    assert isinstance(teacher_md, str) and isinstance(student_md, str)

    assert latex_formula in teacher_md
    assert latex_formula in student_md
    assert "Đáp án dành cho giáo viên" in teacher_md
    assert "Đáp án dành cho giáo viên" not in student_md
    assert plan.answer not in student_md

    practice = next(act for act in plan.activities if act.id == "practice")
    for tier_task in practice.tiers:
        assert tier_task.answer in teacher_md
        assert tier_task.answer not in student_md
        assert tier_task.task in student_md


def test_demo_plan_without_structured_tiers_exports_cleanly_in_both_modes():
    profile = ClassroomProfile(
        duration_min=45,
        class_size=40,
        support_pct=30,
        standard_pct=50,
        extension_pct=20,
        equipment="Bảng và máy chiếu",
    )
    demo = build_demo_plan(profile)

    teacher_raw = exporter.export_plan(demo, fmt="docx", include_answers=True)
    student_raw = exporter.export_plan(demo, fmt="docx", include_answers=False)
    assert isinstance(teacher_raw, bytes) and isinstance(student_raw, bytes)

    _, teacher_text, _ = _extract_docx_all_text(teacher_raw)
    _, student_text, student_xml = _extract_docx_all_text(student_raw)

    assert demo.answer in teacher_text
    assert demo.answer not in student_text
    assert demo.answer not in student_xml
    assert "đáp án" not in student_text.lower()
    assert demo.worksheet[0] in student_text


def test_export_docx_embeds_plot_images_hook():
    plan = _load_v4_plan()
    png_bytes = _make_sample_png_bytes()

    teacher_raw = exporter.export_docx(
        plan,
        include_answers=True,
        plot_images=[("Đồ thị parabol y = x^2 - 4x + 3", png_bytes)],
    )
    doc, text, _ = _extract_docx_all_text(teacher_raw)
    assert len(doc.inline_shapes) == 1
    assert "Đồ thị parabol y = x^2 - 4x + 3" in text


def test_build_export_filename_and_format_error_handling():
    plan_t2 = _load_v4_plan().model_copy(update={"lesson_id": "B16", "version": 2})
    plan_t1 = _load_v4_plan().model_copy(update={"lesson_id": "B03", "version": 1, "source": "Toán 10 · Tập 1"})

    assert exporter.build_export_filename(plan_t2, "docx", include_answers=True) == "Toan10_T2_B16_Giao_an_v2.docx"
    assert exporter.build_export_filename(plan_t2, "docx", include_answers=False) == "Toan10_T2_B16_Phieu_hoc_tap_v2.docx"
    assert exporter.build_export_filename(plan_t2, "pdf", include_answers=True) == "Toan10_T2_B16_Giao_an_v2.pdf"
    assert exporter.build_export_filename(plan_t2, "pdf", include_answers=False) == "Toan10_T2_B16_Phieu_hoc_tap_v2.pdf"
    assert exporter.build_export_filename(plan_t1, "md", include_answers=True) == "Toan10_T1_B03_Giao_an_v1.md"

    with pytest.raises(ValueError, match="Unsupported export format"):
        exporter.export_plan(plan_t2, fmt="html", include_answers=True)  # type: ignore[arg-type]


def test_teacher_pdf_renders_vietnamese_structure_plots_and_answers():
    plan = _load_v4_plan()
    raw_pdf = exporter.export_plan(plan, fmt="pdf", include_answers=True)
    assert isinstance(raw_pdf, bytes)
    assert raw_pdf.startswith(b"%PDF-")

    doc = pymupdf.open(stream=raw_pdf, filetype="pdf")
    try:
        assert len(doc) >= 5
        total_images = sum(len(page.get_images()) for page in doc)
        assert total_images == 2
        text = "\n".join(page.get_text() for page in doc)
    finally:
        doc.close()

    norm_text = " ".join(text.split())
    assert "KẾ HOẠCH BÀI DẠY: HÀM SỐ BẬC HAI" in norm_text
    assert "ĐÁP ÁN DÀNH CHO GIÁO VIÊN" in norm_text
    assert " ".join(plan.objectives[0].split()) in norm_text
    assert " ".join(plan.answer.split()) in norm_text
    assert "T2_B16_THM01" in norm_text
    practice = next(act for act in plan.activities if act.id == "practice")
    for tier_task in practice.tiers:
        assert " ".join(tier_task.answer.split()) in norm_text


def test_student_pdf_strictly_prevents_answer_and_plot_leakage():
    plan = _load_v4_plan()
    raw_pdf = exporter.export_plan(plan, fmt="pdf", include_answers=False)
    assert isinstance(raw_pdf, bytes)
    assert raw_pdf.startswith(b"%PDF-")

    doc = pymupdf.open(stream=raw_pdf, filetype="pdf")
    try:
        assert len(doc) >= 3
        assert sum(len(page.get_images()) for page in doc) == 0
        text = "\n".join(page.get_text() for page in doc)
    finally:
        doc.close()

    norm_text = " ".join(text.split())
    lower_text = norm_text.lower()
    assert "PHIẾU HỌC TẬP — MỨC A (HỖ TRỢ)" in norm_text
    assert "PHIẾU HỌC TẬP — MỨC B (TIÊU CHUẨN)" in norm_text
    assert "PHIẾU HỌC TẬP — MỨC C (MỞ RỘNG)" in norm_text
    assert " ".join(plan.answer.split()) not in norm_text
    assert "đáp án" not in lower_text
    assert "live pivot" not in lower_text
    practice = next(act for act in plan.activities if act.id == "practice")
    for tier_task in practice.tiers:
        assert " ".join(tier_task.task.split()) in norm_text
        assert " ".join(tier_task.answer.split()) not in norm_text


def test_pdf_export_handles_math_angle_brackets_safely():
    plan = _load_v4_plan().model_copy(
        update={
            "shared_core_task": "Xét dấu a < 0 và giải bất phương trình x^2 - 4x + 3 <= 0 với x > 2."
        }
    )
    raw_pdf = exporter.export_plan(plan, fmt="pdf", include_answers=True)
    doc = pymupdf.open(stream=raw_pdf, filetype="pdf")
    try:
        text = "\n".join(page.get_text() for page in doc)
    finally:
        doc.close()

    assert "a < 0" in text
    assert "x > 2" in text
    assert "x^2 - 4x + 3 <= 0" in text


def test_teacher_docx_auto_renders_and_deduplicates_plotter_images_while_student_has_zero():
    plan = _load_v4_plan()

    # Teacher DOCX auto-renders 2 unique parabolas (x^2 - 4x + 3 deduplicated, plus -x^2 + 4x - 5)
    teacher_raw = exporter.export_plan(plan, fmt="docx", include_answers=True)
    assert isinstance(teacher_raw, bytes)
    teacher_doc, teacher_text, _ = _extract_docx_all_text(teacher_raw)
    assert len(teacher_doc.inline_shapes) == 2
    assert "Hình vẽ / Đồ thị minh họa" in teacher_text
    assert "Đồ thị hàm số bậc hai (Parabol)" in teacher_text

    # Student DOCX MUST NOT auto-embed solution-annotated plots or leak answers
    student_raw = exporter.export_plan(plan, fmt="docx", include_answers=False)
    assert isinstance(student_raw, bytes)
    student_doc, student_text, student_xml = _extract_docx_all_text(student_raw)
    assert len(student_doc.inline_shapes) == 0
    assert "Hình vẽ / Đồ thị minh họa" not in student_text
    assert plan.answer not in student_xml


def test_render_plan_plot_images_covers_all_4_families_and_skips_non_plottable():
    base = _load_v4_plan()
    practice = next(act for act in base.activities if act.id == "practice")
    synthetic_tiers = [
        TierTask(
            tier="support",
            task="Tìm đỉnh parabol y = x^2 - 2x - 3.",
            answer="I(1; -4)",
            verification=QuadraticVertexSpec(a=1, b=-2, c=-3, expected_x=1, expected_y=-4),
        ),
        TierTask(
            tier="standard",
            task="Tìm giao của A = {1, 2, 3} và B = {2, 3, 4}.",
            answer="{2, 3}",
            verification=FiniteSetSpec(
                operation="intersection",
                set_a=[1, 2, 3],
                set_b=[2, 3, 4],
                expected_set=[2, 3],
            ),
        ),
        TierTask(
            tier="extension",
            task="Tính trung bình và trung vị mẫu 5, 6, 7, 8, 9.",
            answer="Mean=7, Median=7",
            verification=SampleStatsSpec(
                values=[5, 6, 7, 8, 9],
                metric="median",
                expected_value=7,
            ),
        ),
    ]
    extra_act = practice.model_copy(
        update={
            "id": "extra_plots",
            "title": "Biểu diễn miền nghiệm & tổ hợp",
            "tiers": [
                TierTask(
                    tier="support",
                    task="Kiểm tra điểm (1; 1) có thuộc miền nghiệm 2x + y <= 4 không.",
                    answer="Có",
                    verification=LinearInequalityPointSpec(
                        a=2, b=1, c=4, relation="<=", x=1, y=1, expected_in_region=True
                    ),
                ),
                TierTask(
                    tier="standard",
                    task="Tính số chỉnh hợp A_5^2.",
                    answer="20",
                    verification=CombinatoricsSpec(operation="A", n=5, k=2, expected_value=20),
                ),
            ],
        }
    )
    updated_activities = [
        act.model_copy(update={"tiers": synthetic_tiers}) if act.id == "practice" else act
        for act in base.activities
    ] + [extra_act]
    multi_plan = base.model_copy(update={"activities": updated_activities})

    plots = exporter.render_plan_plot_images(multi_plan)
    assert len(plots) == 4
    for caption, png_bytes in plots:
        assert caption
        assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")


def test_export_docx_survives_plotter_failure_gracefully(monkeypatch):
    plan = _load_v4_plan()

    def _boom(_spec):
        raise ValueError("bad params")

    monkeypatch.setattr(exporter, "render_plot", _boom)
    raw = exporter.export_plan(plan, fmt="docx", include_answers=True)
    assert isinstance(raw, bytes)
    doc, text, _ = _extract_docx_all_text(raw)
    assert len(doc.inline_shapes) == 0
    assert "KẾ HOẠCH BÀI DẠY" in text
