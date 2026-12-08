"""DOCX, Markdown, and PDF export from a single validated LessonPlan JSON (TV4 interface)."""

from __future__ import annotations

from .schemas import ExportFormat, LessonPlan


def export_plan(
    plan: LessonPlan,
    fmt: ExportFormat = "md",
    *,
    include_answers: bool = True,
) -> bytes | str:
    """Export a validated LessonPlan into Markdown, DOCX, or PDF without calling an LLM."""
    if fmt == "md":
        return export_markdown(plan, include_answers=include_answers)
    raise NotImplementedError(f"TV4 (feat/ui-export) implements export_plan for format '{fmt}'.")


def export_markdown(plan: LessonPlan, *, include_answers: bool = True) -> str:
    """Render a LessonPlan into clean Markdown with optional teacher answer key."""
    lines = [
        f"# {plan.title}",
        "",
        plan.source,
        "",
        f"{plan.profile.duration_min} phút · {plan.profile.class_size} học sinh",
        "",
        "## Mục tiêu",
        "",
        *(f"- {objective}" for objective in plan.objectives),
        "",
        "## Tiến trình",
    ]
    for activity in plan.activities:
        lines.extend([
            "",
            f"### {activity.phase} — {activity.title} ({activity.minutes} phút)",
            "",
            activity.description,
        ])
    lines.extend([
        "",
        "## Phiếu phân hóa",
        "",
        *(f"- {task}" for task in plan.worksheet),
    ])
    if include_answers:
        lines.extend([
            "",
            "## Đáp án dành cho giáo viên",
            "",
            plan.answer,
        ])
    lines.append("")
    return "\n".join(lines)
