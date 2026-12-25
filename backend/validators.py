"""Deterministic non-LLM lesson-plan validators and SymPy math bridge (TV3)."""

from __future__ import annotations

import math
import re
from unicodedata import normalize

from pydantic import ValidationError

from .answer_check import plan_questions
from .arithmetic_check import find_wrong_equalities
from .math_verifier import check_tier_spec_consistency, counting_formula_warning, verify_plan_math
from .schemas import CurriculumSpec, Issue, LessonPlan, MathVerificationResult, RetrievedContext
from .student_safety import find_answer_leaks

_CHUNK_LESSON_RE = re.compile(
    r"^T[12]_(?:(B\d{2})_[A-Z0-9_]+|(C\d{2})_(?:REV|EXR?|ACT)(?:_[A-Z0-9_]+|\d+[A-Z0-9_]*))$"
)

_STIGMATIZING_PHRASES = (
    "học sinh yếu kém",
    "học sinh yếu",
    "học sinh kém",
    "học sinh dốt",
    "học sinh giỏi",
    "nhóm yếu kém",
    "nhóm yếu",
    "nhóm kém",
    "nhóm dốt",
    "nhóm giỏi",
)

_STIGMATIZING_LABEL_RE = re.compile(
    r"(?<!\w)(?:"
    + "|".join(r"\s+".join(re.escape(part) for part in phrase.split()) for phrase in _STIGMATIZING_PHRASES)
    + r")(?!\w)",
    re.IGNORECASE | re.UNICODE,
)

_PAGE_REF_RE = re.compile(
    r"(?<!\w)(?:trang|tr\.?)\s*(\d+(?:\s*[-–—]\s*\d+)?(?:\s*,\s*\d+(?:\s*[-–—]\s*\d+)?)*)",
    re.IGNORECASE | re.UNICODE,
)

_NEGATION_PREFIX_RE = re.compile(
    r"(?<!\w)(?:"
    r"không\s+(?:dùng|sử\s+dụng|áp\s+dụng|được\s+dùng|được\s+sử\s+dụng|cần\s+dùng|cần\s+sử\s+dụng)|"
    r"chưa\s+(?:dùng|sử\s+dụng|học|áp\s+dụng)|"
    r"tránh\s+(?:dùng|sử\s+dụng|áp\s+dụng)|"
    r"cấm\s+(?:dùng|sử\s+dụng|áp\s+dụng)"
    r")\s*$",
    re.IGNORECASE | re.UNICODE,
)


def _normalize_text(text: str) -> str:
    return normalize("NFC", text)


def _extract_lesson_id_from_chunk_id(chunk_id: str) -> str | None:
    """Extract canonical lesson ID (e.g. 'B17' or 'C06_REV') from a textbook chunk ID."""
    match = _CHUNK_LESSON_RE.match(chunk_id.strip())
    if match is None:
        return None
    if match.group(1):
        return match.group(1)
    return f"{match.group(2)}_REV"


def _extract_claimed_page_ranges(source_text: str) -> list[tuple[int, int]]:
    """Extract (start, end) page references via 'tr. X' or 'trang X' from plan.source."""
    ranges: list[tuple[int, int]] = []
    for match in _PAGE_REF_RE.finditer(_normalize_text(source_text)):
        raw_spec = match.group(1)
        for token in raw_spec.split(","):
            part = token.strip()
            range_match = re.match(r"^(\d+)\s*[-–—]\s*(\d+)$", part)
            if range_match:
                ranges.append((int(range_match.group(1)), int(range_match.group(2))))
            elif part.isdigit():
                val = int(part)
                ranges.append((val, val))
    return ranges


def _extract_claimed_pages(source_text: str) -> set[int]:
    """Extract page numbers/ranges referenced via 'tr. X' or 'trang X' from plan.source."""
    pages: set[int] = set()
    for start, end in _extract_claimed_page_ranges(source_text):
        if start == end:
            if start > 0:
                pages.add(start)
        elif 0 < start <= end and (end - start) <= 200:
            pages.update(range(start, end + 1))
    return pages


def _format_error_location(loc: tuple[str | int, ...]) -> str:
    if not loc:
        return "plan"
    parts: list[str] = []
    for item in loc:
        if isinstance(item, int):
            if parts:
                parts[-1] = f"{parts[-1]}[{item}]"
            else:
                parts.append(f"[{item}]")
        else:
            parts.append(str(item))
    return ".".join(parts)


def _extract_activity_id_from_loc(plan: LessonPlan, loc: tuple[str | int, ...]) -> str | None:
    if len(loc) >= 2 and loc[0] == "activities" and isinstance(loc[1], int):
        idx = loc[1]
        activities = getattr(plan, "activities", None)
        if isinstance(activities, list) and 0 <= idx < len(activities):
            return getattr(activities[idx], "id", None)
    return None


def _iter_plan_text_fields(plan: LessonPlan) -> list[tuple[str | None, str, str]]:
    """Yield (activity_id, field_path, text) across plan, activities, and tiers."""
    fields: list[tuple[str | None, str, str]] = [
        (None, "title", plan.title),
    ]
    if plan.shared_core_task is not None:
        fields.append((None, "shared_core_task", plan.shared_core_task))
    for idx, item in enumerate(plan.worksheet):
        fields.append((None, f"worksheet[{idx}]", item))
    fields.append((None, "answer", plan.answer))
    for idx, rule in enumerate(plan.pivot_rules):
        fields.append((None, f"pivot_rules[{idx}]", rule))

    for i, act in enumerate(plan.activities):
        act_id = act.id
        fields.extend(
            [
                (act_id, f"activities[{i}].title", act.title),
                (act_id, f"activities[{i}].description", act.description),
                (act_id, f"activities[{i}].teacher_action", act.teacher_action),
                (act_id, f"activities[{i}].student_action", act.student_action),
                (act_id, f"activities[{i}].expected_product", act.expected_product),
            ]
        )
        if act.shared_core is not None:
            fields.append((act_id, f"activities[{i}].shared_core", act.shared_core))
        for j, tier in enumerate(act.tiers):
            fields.append((act_id, f"activities[{i}].tiers[{j}].task", tier.task))
            for k, hint in enumerate(tier.hints):
                fields.append((act_id, f"activities[{i}].tiers[{j}].hints[{k}]", hint))
            fields.append((act_id, f"activities[{i}].tiers[{j}].expected_product", tier.expected_product))
            fields.append((act_id, f"activities[{i}].tiers[{j}].answer", tier.answer))
    for idx, item in enumerate(plan.exit_ticket):
        fields.append((None, f"exit_ticket[{idx}].question", item.question))
        for opt_idx, opt in enumerate(item.options):
            fields.append((None, f"exit_ticket[{idx}].options[{opt_idx}]", opt))
        fields.append((None, f"exit_ticket[{idx}].answer", item.answer))
    return fields


def _iter_citation_fields(plan: LessonPlan) -> list[tuple[str | None, str, list[str]]]:
    """Yield (activity_id, field_path, source_chunk_ids) across plan, activities, and tiers."""
    fields: list[tuple[str | None, str, list[str]]] = [
        (None, "source_chunk_ids", list(plan.source_chunk_ids)),
    ]
    for i, act in enumerate(plan.activities):
        fields.append((act.id, f"activities[{i}].source_chunk_ids", list(act.source_chunk_ids)))
        for j, tier in enumerate(act.tiers):
            fields.append(
                (
                    act.id,
                    f"activities[{i}].tiers[{j}].source_chunk_ids",
                    list(tier.source_chunk_ids),
                )
            )
    for idx, item in enumerate(plan.exit_ticket):
        fields.append((None, f"exit_ticket[{idx}].source_chunk_ids", list(item.source_chunk_ids)))
    return fields


def map_citation_pages(plan: LessonPlan, context: RetrievedContext) -> dict[str, int]:
    """Map every cited chunk_id in the plan to its verified printed_page from chunk metadata."""
    chunks_by_id = {chunk.chunk_id: chunk for chunk in context.all_chunks()}
    page_map: dict[str, int] = {}
    for _, _, chunk_ids in _iter_citation_fields(plan):
        for chunk_id in chunk_ids:
            chunk = chunks_by_id.get(chunk_id)
            if chunk is not None and chunk.printed_page is not None:
                page_map[chunk_id] = chunk.printed_page
    return page_map


def _validate_schema_structure(plan: LessonPlan) -> list[Issue]:
    """Group 1: Re-validate Pydantic contract, non-empty activities, unique activity & tier IDs."""
    issues: list[Issue] = []

    try:
        LessonPlan.model_validate(plan.model_dump())
    except ValidationError as exc:
        for err in exc.errors():
            loc = tuple(err.get("loc", ()))
            field_path = _format_error_location(loc)
            activity_id = _extract_activity_id_from_loc(plan, loc)
            issues.append(
                Issue(
                    severity="critical",
                    source="validator",
                    code="SCHEMA_INVALID",
                    activity_id=activity_id,
                    field_path=field_path,
                    evidence=f"Dữ liệu giáo án vi phạm schema tại '{field_path}': {err.get('msg', 'invalid')}.",
                    suggestion="Chuẩn hóa lại trường dữ liệu theo đúng schema LessonPlan v4.0.",
                )
            )
    except (TypeError, ValueError, AttributeError) as exc:
        issues.append(
            Issue(
                severity="critical",
                source="validator",
                code="SCHEMA_INVALID",
                activity_id=None,
                field_path="plan",
                evidence=f"Không thể xác thực cấu trúc LessonPlan: {exc}.",
                suggestion="Kiểm tra lại kiểu dữ liệu và các trường bắt buộc của LessonPlan.",
            )
        )

    if not plan.activities:
        issues.append(
            Issue(
                severity="critical",
                source="validator",
                code="EMPTY_ACTIVITIES",
                activity_id=None,
                field_path="activities",
                evidence="Giáo án không có hoạt động dạy học nào (activities rỗng).",
                suggestion="Bổ sung đầy đủ các hoạt động dạy học theo tiến trình tiết học.",
            )
        )
        return issues

    seen_activity_ids: set[str] = set()
    for i, act in enumerate(plan.activities):
        if act.id in seen_activity_ids:
            issues.append(
                Issue(
                    severity="critical",
                    source="validator",
                    code="DUPLICATE_ACTIVITY_ID",
                    activity_id=act.id,
                    field_path=f"activities[{i}].id",
                    evidence=f"Mã hoạt động '{act.id}' bị trùng lặp ở activities[{i}].",
                    suggestion="Đặt mã id duy nhất cho từng hoạt động trong giáo án.",
                )
            )
        else:
            seen_activity_ids.add(act.id)

        seen_tiers: set[str] = set()
        for j, tier_task in enumerate(act.tiers):
            if tier_task.tier in seen_tiers:
                issues.append(
                    Issue(
                        severity="critical",
                        source="validator",
                        code="DUPLICATE_TIER",
                        activity_id=act.id,
                        field_path=f"activities[{i}].tiers[{j}].tier",
                        evidence=(
                            f"Hoạt động '{act.id}' chứa tầng phân hóa '{tier_task.tier}' bị trùng lặp "
                            f"tại activities[{i}].tiers[{j}]."
                        ),
                        suggestion="Mỗi tầng support/standard/extension chỉ được xuất hiện tối đa một lần trong một hoạt động.",
                    )
                )
            else:
                seen_tiers.add(tier_task.tier)

    return issues


def _validate_time(plan: LessonPlan, spec: CurriculumSpec | None = None) -> list[Issue]:
    """Group 2: Validate sequential activity minutes + buffer against budget without summing parallel tiers."""
    issues: list[Issue] = []
    budget_min = spec.duration_min if spec is not None else plan.profile.duration_min
    if budget_min <= 0:
        return issues

    default_buffer = math.ceil(0.1 * budget_min)
    min_buffer = spec.buffer_min if (spec is not None and spec.buffer_min > 0) else default_buffer
    total_minutes = sum(act.minutes for act in plan.activities)

    if plan.buffer_min < min_buffer:
        issues.append(
            Issue(
                severity="major",
                source="validator",
                code="INSUFFICIENT_BUFFER",
                activity_id=None,
                field_path="buffer_min",
                evidence=(
                    f"Thời gian dự phòng buffer_min = {plan.buffer_min} phút nhỏ hơn mức tối thiểu "
                    f"{min_buffer} phút (10% của {budget_min} phút)."
                ),
                suggestion=f"Tăng buffer_min lên tối thiểu {min_buffer} phút.",
            )
        )

    used_minutes = total_minutes + plan.buffer_min
    effective_buffer = max(plan.buffer_min, min_buffer)
    if used_minutes > budget_min:
        issues.append(
            Issue(
                severity="critical",
                source="validator",
                code="TIME_BUDGET_EXCEEDED",
                activity_id=None,
                field_path="activities",
                evidence=(
                    f"Tổng thời lượng {total_minutes} phút + buffer {plan.buffer_min} phút = "
                    f"{used_minutes} phút vượt quá ngân sách {budget_min} phút."
                ),
                suggestion=f"Điều chỉnh thời lượng các hoạt động sao cho tổng phút + buffer_min <= {budget_min}.",
            )
        )
    elif (total_minutes + effective_buffer) > budget_min:
        issues.append(
            Issue(
                severity="critical",
                source="validator",
                code="TIME_BUDGET_EXCEEDED",
                activity_id=None,
                field_path="activities",
                evidence=(
                    f"Tổng thời lượng {total_minutes} phút cộng dự phòng tối thiểu {min_buffer} phút = "
                    f"{total_minutes + min_buffer} phút vượt quá ngân sách {budget_min} phút "
                    f"(buffer_min = {plan.buffer_min})."
                ),
                suggestion=(
                    f"Giảm thời lượng hoạt động để đảm bảo tổng phút + tối thiểu {min_buffer} phút dự phòng "
                    f"<= {budget_min}."
                ),
            )
        )

    return issues


def _validate_profile(plan: LessonPlan) -> list[Issue]:
    """Group 3: Validate classroom profile integrity, required tiers, and anti-stigmatization labels."""
    issues: list[Issue] = []
    profile = plan.profile

    pct_sum = profile.support_pct + profile.standard_pct + profile.extension_pct
    invalid_pct_range = any(
        not (0 <= pct <= 100) for pct in (profile.support_pct, profile.standard_pct, profile.extension_pct)
    )
    if profile.class_size <= 0 or profile.duration_min <= 0 or invalid_pct_range or pct_sum != 100:
        issues.append(
            Issue(
                severity="critical",
                source="validator",
                code="PROFILE_INVALID",
                activity_id=None,
                field_path="profile",
                evidence=(
                    f"Hồ sơ lớp học không hợp lệ: class_size={profile.class_size}, "
                    f"duration_min={profile.duration_min}, tổng tỷ lệ 3 nhóm={pct_sum}%."
                ),
                suggestion="Đảm bảo class_size > 0, duration_min > 0 và tổng support_pct + standard_pct + extension_pct == 100.",
            )
        )

    required_tiers = [
        tier_name
        for tier_name, pct in (
            ("support", profile.support_pct),
            ("standard", profile.standard_pct),
            ("extension", profile.extension_pct),
        )
        if pct > 0
    ]

    has_tiered_activity = False
    for i, act in enumerate(plan.activities):
        if not act.tiers:
            continue
        has_tiered_activity = True
        present_tiers = {task.tier for task in act.tiers}
        missing_tiers = [tier_name for tier_name in required_tiers if tier_name not in present_tiers]
        if missing_tiers:
            missing_str = ", ".join(missing_tiers)
            present_str = ", ".join(sorted(present_tiers))
            issues.append(
                Issue(
                    severity="critical",
                    source="validator",
                    code="MISSING_REQUIRED_TIER",
                    activity_id=act.id,
                    field_path=f"activities[{i}].tiers",
                    evidence=(
                        f"Hồ sơ lớp yêu cầu các tầng ({', '.join(required_tiers)}) nhưng hoạt động "
                        f"'{act.id}' chỉ có ({present_str}), thiếu ({missing_str})."
                    ),
                    suggestion=f"Bổ sung đầy đủ tầng ({missing_str}) cùng mục tiêu trọng tâm với các tầng còn lại.",
                )
            )

    if len(required_tiers) > 1 and not has_tiered_activity:
        issues.append(
            Issue(
                severity="critical",
                source="validator",
                code="MISSING_DIFFERENTIATED_ACTIVITY",
                activity_id=None,
                field_path="activities",
                evidence=(
                    f"Hồ sơ lớp có {len(required_tiers)} nhóm phân hóa ({', '.join(required_tiers)}) "
                    "nhưng không có hoạt động nào thiết kế nhiệm vụ theo tầng (tiers)."
                ),
                suggestion="Thiết kế ít nhất 1 hoạt động luyện tập phân hóa Shared Core với đầy đủ các tầng theo hồ sơ lớp.",
            )
        )

    seen_labels: set[tuple[str, str]] = set()
    for activity_id, field_path, text in _iter_plan_text_fields(plan):
        norm_text = _normalize_text(text)
        for match in _STIGMATIZING_LABEL_RE.finditer(norm_text):
            matched = match.group(0)
            key = (field_path, matched.lower())
            if key in seen_labels:
                continue
            seen_labels.add(key)
            issues.append(
                Issue(
                    severity="major",
                    source="validator",
                    code="STIGMATIZING_LABEL",
                    activity_id=activity_id,
                    field_path=field_path,
                    evidence=f"Phát hiện nhãn dán phân biệt đối xử '{matched}' trong '{field_path}'.",
                    suggestion="Thay bằng nhãn trung tính theo chuẩn V4.0: nhóm Hỗ trợ / Tiêu chuẩn / Mở rộng hoặc nhóm A / B / C.",
                )
            )

    return issues


def _validate_objectives(plan: LessonPlan, spec: CurriculumSpec | None = None) -> list[Issue]:
    """Group 4: Validate non-empty lesson objectives and alignment with confirmed spec objectives."""
    issues: list[Issue] = []

    if not plan.objectives or all(not obj.strip() for obj in plan.objectives):
        issues.append(
            Issue(
                severity="critical",
                source="validator",
                code="MISSING_OBJECTIVES",
                activity_id=None,
                field_path="objectives",
                evidence="Danh sách mục tiêu bài học (objectives) bị rỗng.",
                suggestion="Bổ sung đầy đủ các mục tiêu bài học đã xác nhận từ CurriculumSpec.",
            )
        )

    if spec is None or not spec.confirmed_objectives:
        return issues

    valid_ids = {obj.id for obj in spec.confirmed_objectives}
    covered_ids: set[str] = set()

    for i, act in enumerate(plan.activities):
        covered_ids.update(act.objective_ids)
        unknown_ids = [oid for oid in act.objective_ids if oid not in valid_ids]
        if unknown_ids:
            issues.append(
                Issue(
                    severity="major",
                    source="validator",
                    code="UNKNOWN_OBJECTIVE_ID",
                    activity_id=act.id,
                    field_path=f"activities[{i}].objective_ids",
                    evidence=(
                        f"Hoạt động '{act.id}' tham chiếu mã mục tiêu không tồn tại trong CurriculumSpec: "
                        f"{', '.join(unknown_ids)}."
                    ),
                    suggestion=f"Chỉ sử dụng các mã mục tiêu hợp lệ: {', '.join(sorted(valid_ids))}.",
                )
            )

    for obj in spec.confirmed_objectives:
        if obj.id not in covered_ids:
            issues.append(
                Issue(
                    severity="critical",
                    source="validator",
                    code="UNCOVERED_OBJECTIVE",
                    activity_id=None,
                    field_path="activities",
                    evidence=f"Mục tiêu '{obj.id}' ({obj.text}) chưa được liên kết với bất kỳ hoạt động nào.",
                    suggestion=f"Gắn '{obj.id}' vào objective_ids của hoạt động tương ứng và đảm bảo nội dung đáp ứng mục tiêu.",
                )
            )

    return issues


def _validate_citations(
    plan: LessonPlan,
    spec: CurriculumSpec | None = None,
    context: RetrievedContext | None = None,
) -> list[Issue]:
    """Group 5: Validate chunk citations across 3 levels (existence & scope) and metadata page alignment."""
    issues: list[Issue] = []

    if context is None and (spec is None or not spec.allowed_chunk_ids):
        return issues

    chunks_by_id = {chunk.chunk_id: chunk for chunk in context.all_chunks()} if context is not None else {}
    valid_chunk_ids = context.all_chunk_ids() if context is not None else set(spec.allowed_chunk_ids)

    if context is not None:
        allowed_lessons = set(context.allowed_lesson_ids)
    else:
        assert spec is not None
        allowed_lessons = {
            lesson_id
            for cid in spec.allowed_chunk_ids
            if (lesson_id := _extract_lesson_id_from_chunk_id(cid)) is not None
        }
        allowed_lessons.add(spec.lesson_id)

    has_context_chunks = context is not None and bool(context.all_chunks())
    has_spec_chunks = spec is not None and bool(spec.allowed_chunk_ids)
    citation_fields = _iter_citation_fields(plan)
    total_citations = sum(len(chunk_ids) for _, _, chunk_ids in citation_fields)
    # The patch agent never sees the retrieved chunks, so the finding itself must name valid IDs.
    current_ids = [chunk.chunk_id for chunk in context.current_lesson_chunks] if context is not None else []
    valid_hint = ", ".join((current_ids or sorted(valid_chunk_ids))[:8]) or "không có mã nào"

    if (has_context_chunks or has_spec_chunks) and total_citations == 0:
        issues.append(
            Issue(
                severity="critical",
                source="validator",
                code="MISSING_CITATIONS",
                activity_id=None,
                field_path="source_chunk_ids",
                evidence=(
                    "Giáo án không có bất kỳ trích dẫn nguồn SGK (source_chunk_ids) nào ở cả 3 mức "
                    "(plan, activities, tiers) dù đã được cung cấp ngữ cảnh SGK."
                ),
                suggestion="Bổ sung ít nhất một mã nguồn chunk hợp lệ từ RetrievedContext cho giáo án và các hoạt động.",
            )
        )

    for activity_id, field_path, chunk_ids in citation_fields:
        seen_in_field: set[str] = set()
        for cid in chunk_ids:
            if cid in seen_in_field:
                continue
            seen_in_field.add(cid)

            if cid in chunks_by_id:
                chunk_lesson = chunks_by_id[cid].lesson_id
                if allowed_lessons and chunk_lesson not in allowed_lessons:
                    issues.append(
                        Issue(
                            severity="critical",
                            source="validator",
                            code="CITATION_OUT_OF_SCOPE",
                            activity_id=activity_id,
                            field_path=field_path,
                            evidence=(
                                f"Nguồn '{cid}' thuộc bài '{chunk_lesson}' không nằm trong tập bài được phép "
                                f"({', '.join(sorted(allowed_lessons))})."
                            ),
                            suggestion=f"Loại bỏ nguồn '{cid}' và chỉ dùng các nguồn thuộc bài được phép.",
                        )
                    )
                continue

            if cid not in valid_chunk_ids:
                parsed_lesson = _extract_lesson_id_from_chunk_id(cid)
                if parsed_lesson is not None and allowed_lessons and parsed_lesson not in allowed_lessons:
                    issues.append(
                        Issue(
                            severity="critical",
                            source="validator",
                            code="CITATION_OUT_OF_SCOPE",
                            activity_id=activity_id,
                            field_path=field_path,
                            evidence=(
                                f"Nguồn '{cid}' thuộc bài '{parsed_lesson}' không nằm trong tập bài được phép "
                                f"({', '.join(sorted(allowed_lessons))})."
                            ),
                            suggestion=f"Loại bỏ nguồn '{cid}' và chỉ sử dụng nguồn thuộc phạm vi bài được phép.",
                        )
                    )
                else:
                    issues.append(
                        Issue(
                            severity="critical",
                            source="validator",
                            code="CITATION_NOT_FOUND",
                            activity_id=activity_id,
                            field_path=field_path,
                            evidence=f"Mã nguồn '{cid}' không tồn tại trong tập context được cấp.",
                            suggestion=f"Thay bằng mã chunk hợp lệ có trong RetrievedContext: {valid_hint}.",
                        )
                    )

    if context is not None:
        claimed_ranges = _extract_claimed_page_ranges(plan.source)
        page_map = map_citation_pages(plan, context)
        actual_pages = set(page_map.values())
        if claimed_ranges and actual_pages:
            invalid_pages: set[int] = set()
            for start, end in claimed_ranges:
                if start <= 0 or end <= 0 or start > end:
                    invalid_pages.update((start, end))
                elif start == end:
                    if start not in actual_pages:
                        invalid_pages.add(start)
                else:
                    if start not in actual_pages:
                        invalid_pages.add(start)
                    if end not in actual_pages:
                        invalid_pages.add(end)
            if invalid_pages:
                sorted_invalid = ", ".join(str(p) for p in sorted(invalid_pages))
                sorted_actual = ", ".join(str(p) for p in sorted(actual_pages))
                issues.append(
                    Issue(
                        severity="major",
                        source="validator",
                        code="CITATION_PAGE_MISMATCH",
                        activity_id=None,
                        field_path="source",
                        evidence=(
                            f"Trường source ghi số trang không hợp lệ ({sorted_invalid}) không nằm trong "
                            f"tập printed_page thực tế của các chunk được trích dẫn ({sorted_actual})."
                        ),
                        suggestion=f"Cập nhật số trang theo đúng metadata SGK: tr. {sorted_actual}.",
                    )
                )

    return issues


def _compile_concept_pattern(concept: str) -> re.Pattern[str] | None:
    tokens = _normalize_text(concept).strip().split()
    if not tokens:
        return None
    body = r"\s+".join(re.escape(token) for token in tokens)
    return re.compile(rf"(?<!\w){body}(?!\w)", re.IGNORECASE | re.UNICODE)


def _validate_scope_keywords(plan: LessonPlan, spec: CurriculumSpec | None = None) -> list[Issue]:
    """Group 6: Emit non-blocking (major) scope warnings for forbidden future concepts using Unicode boundaries."""
    if spec is None or not spec.forbidden_concepts:
        return []

    compiled_concepts: list[tuple[str, re.Pattern[str]]] = []
    for concept in spec.forbidden_concepts:
        pattern = _compile_concept_pattern(concept)
        if pattern is not None:
            compiled_concepts.append((concept, pattern))

    if not compiled_concepts:
        return []

    issues: list[Issue] = []
    for activity_id, field_path, text in _iter_plan_text_fields(plan):
        norm_text = _normalize_text(text)
        for concept, pattern in compiled_concepts:
            for match in pattern.finditer(norm_text):
                prefix = norm_text[: match.start()]
                if _NEGATION_PREFIX_RE.search(prefix):
                    continue
                issues.append(
                    Issue(
                        severity="major",
                        source="validator",
                        code="SCOPE_KEYWORD_WARNING",
                        activity_id=activity_id,
                        field_path=field_path,
                        evidence=(
                            f"Phát hiện từ khóa vượt chương trình '{concept}' trong '{field_path}' "
                            f"(cần Critic thẩm định ngữ cảnh)."
                        ),
                        suggestion=(
                            f"Kiểm tra lại ngữ cảnh sử dụng '{concept}' và thay thế bằng kiến thức phù hợp phạm vi bài học."
                        ),
                    )
                )
                break

    return issues


def _validate_student_text(plan: LessonPlan) -> list[Issue]:
    """Flag student-facing text (hints, shared core, tasks) that states an answer."""
    return [
        Issue(
            severity="major",
            source="validator",
            code="ANSWER_LEAK_IN_STUDENT_TEXT",
            activity_id=leak.activity_id,
            field_path=leak.field_path,
            evidence=f"Nội dung học sinh nhìn thấy có vẻ nêu luôn đáp án: '{leak.excerpt}'.",
            suggestion="Chuyển đáp án sang trường answer và viết lại phần này thành gợi ý từng bước.",
        )
        for leak in find_answer_leaks(plan)
    ]


def _validate_arithmetic(plan: LessonPlan) -> list[Issue]:
    """Recompute every numeric equality written in an answer, such as "\\frac{73}{10} = 7.4"."""
    fields = [(question.activity_id, question.field_path, question.answer) for question in plan_questions(plan)]
    fields.extend(
        (activity.id, f"activities[{i}].tiers[{j}].expected_product", tier.expected_product)
        for i, activity in enumerate(plan.activities)
        for j, tier in enumerate(activity.tiers)
    )
    fields.append((None, "answer", plan.answer))
    return [
        Issue(
            severity="critical",
            source="validator",
            code="ARITHMETIC_ERROR",
            activity_id=activity_id,
            field_path=field_path,
            evidence=f"Phép tính sai: {wrong[0]}.",
            suggestion="Tính lại rồi sửa phép tính này và mọi kết quả suy ra từ nó.",
        )
        for activity_id, field_path, text in fields
        if (wrong := find_wrong_equalities(text or ""))
    ]


def _validate_math(plan: LessonPlan, results: list[MathVerificationResult]) -> list[Issue]:
    """Group 7: Verify tier math specifications via SymPy and check task-vs-spec consistency."""
    issues: list[Issue] = []
    tier_slots = [
        (i, j, act, tier)
        for i, act in enumerate(plan.activities)
        for j, tier in enumerate(act.tiers)
    ]
    for (i, j, act, tier), res in zip(tier_slots, results, strict=True):
        verif_path = f"activities[{i}].tiers[{j}].verification"
        if res.status == "FAIL":
            wrong_formula = counting_formula_warning(tier)
            issues.append(
                Issue(
                    severity="critical",
                    source="math_verifier",
                    code="MATH_VERIFICATION_FAILED",
                    activity_id=act.id,
                    field_path=verif_path,
                    evidence=res.reason or f"Kiểm chứng toán học thất bại tại '{verif_path}'.",
                    # The declared formula may be the wrong part, so never tell the model to copy its result.
                    suggestion=(
                        f"Tự giải lại đề trước khi sửa. {wrong_formula} Vì vậy KHÔNG lấy {res.computed_answer} làm đáp án: "
                        "thay verification bằng numeric_expression tính trọn kết quả của đề, chỉ sửa đáp án nếu giải "
                        "lại thấy sai."
                        if wrong_formula else
                        "Tự giải lại đề trước khi sửa. Nếu verification mô tả đúng đề thì đáp án phải là "
                        f"{res.computed_answer}. Nếu đáp án đang đúng thì giữ đáp án và sửa verification cho khớp đề."
                    ),
                )
            )
        elif res.status == "ERROR":
            issues.append(
                Issue(
                    severity="critical",
                    source="math_verifier",
                    code="MATH_VERIFICATION_ERROR",
                    activity_id=act.id,
                    field_path=verif_path,
                    evidence=res.reason or f"Lỗi kiểm chứng toán học tại '{verif_path}'.",
                    suggestion="Kiểm tra lại tham số và biểu thức toán học trong verification spec.",
                )
            )
        elif res.status == "UNSUPPORTED":
            issues.append(
                Issue(
                    severity="minor",
                    source="math_verifier",
                    code="MATH_VERIFICATION_UNSUPPORTED",
                    activity_id=act.id,
                    field_path=verif_path,
                    evidence=res.reason or f"Tầng '{tier.tier}' chưa có verification spec được hỗ trợ.",
                    suggestion="Bổ sung MathVerificationSpec phù hợp nếu là dạng toán định lượng, hoặc chuyển giáo viên/Critic rà soát.",
                )
            )
        elif res.status == "PASS":
            for warning in check_tier_spec_consistency(tier):
                issues.append(
                    Issue(
                        severity="minor",
                        source="math_verifier",
                        code="MATH_TASK_SPEC_MISMATCH",
                        activity_id=act.id,
                        field_path=f"activities[{i}].tiers[{j}].task",
                        evidence=warning,
                        suggestion="Đối chiếu lại đề bài, đáp án và tham số verification để đảm bảo nhất quán.",
                    )
                )

    return issues


def run_validators(
    plan: LessonPlan,
    spec: CurriculumSpec | None = None,
    context: RetrievedContext | None = None,
) -> list[Issue]:
    """Run hard validators (schema, time, profile, objective, citation, scope, math)."""
    issues, _ = run_validators_with_math(plan, spec, context)
    return issues


def run_validators_with_math(
    plan: LessonPlan,
    spec: CurriculumSpec | None = None,
    context: RetrievedContext | None = None,
) -> tuple[list[Issue], list[MathVerificationResult]]:
    """Return validator findings and the same SymPy results used to derive them."""
    issues: list[Issue] = []
    issues.extend(_validate_schema_structure(plan))
    issues.extend(_validate_time(plan, spec))
    issues.extend(_validate_profile(plan))
    issues.extend(_validate_objectives(plan, spec))
    issues.extend(_validate_citations(plan, spec, context))
    issues.extend(_validate_scope_keywords(plan, spec))
    issues.extend(_validate_student_text(plan))
    issues.extend(_validate_arithmetic(plan))
    math_results = verify_plan_math(plan)
    issues.extend(_validate_math(plan, math_results))
    return issues, math_results
