"""Strict unit tests for TV4 DOCX and Markdown exporter (zero answer leakage & layout)."""

from __future__ import annotations

import io
import zipfile

import matplotlib
import pytest
from docx import Document

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from backend import exporter  # noqa: E402
from backend.graph import build_demo_plan  # noqa: E402
from backend.schemas import ClassroomProfile, LessonPlan  # noqa: E402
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
    assert exporter.build_export_filename(plan_t1, "md", include_answers=True) == "Toan10_T1_B03_Giao_an_v1.md"

    with pytest.raises(NotImplementedError, match="P1"):
        exporter.export_plan(plan_t2, fmt="pdf", include_answers=True)

    with pytest.raises(ValueError, match="Unsupported export format"):
        exporter.export_plan(plan_t2, fmt="html", include_answers=True)  # type: ignore[arg-type]
