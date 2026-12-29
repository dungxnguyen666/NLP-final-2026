"""Tell the teacher, in plain words, what was checked in a lesson plan and what still needs a look."""

from __future__ import annotations

import re
from collections.abc import Sequence

from .answer_check import plan_questions
from .math_verifier import verify_plan_math
from .schemas import LessonPlan

_TIER_CODES = {"support": "A", "standard": "B", "extension": "C"}
_CODE_RE = re.compile(r"^([A-Z][A-Z0-9_]+)\s*:\s*")
# Notices that only repeat the status. They also show that the reviewer has read this version.
_REVIEWED_NOTICES = ("giáo án chưa qua đầy đủ kiểm định", "sau khi sửa vẫn còn chỗ cần giáo viên")

_ANSWER_MESSAGES = {
    "MATH_VERIFICATION_ERROR": "Phần mềm toán không đọc được phép tính ở một câu. Giáo viên tự tính lại câu đó.",
    "MATH_TASK_SPEC_MISMATCH": (
        "Phép tính mà phần mềm toán kiểm lại có số liệu không trùng hẳn với đề. Giáo viên đối chiếu đáp án với đề."
    ),
    "ANSWER_LEAK_IN_STUDENT_TEXT": (
        "Có đề bài hoặc gợi ý ghi sẵn đáp án. Phiếu học sinh đã ẩn chỗ đó, giáo viên nên viết lại."
    ),
}
_OTHER_MESSAGES = {
    "TIME_BUDGET_EXCEEDED": "Tổng số phút các hoạt động dài hơn tiết học. Nên rút ngắn một hoạt động.",
    "INSUFFICIENT_BUFFER": "Thời gian dự phòng hơi ít.",
    "WORKFLOW_DRAFT": "Bước soạn bị ngắt giữa chừng. Giáo viên đọc kỹ cả giáo án trước khi dạy.",
    "WORKFLOW_PATCH": "Bước tự sửa bị ngắt giữa chừng, hệ thống giữ lại bản tốt nhất đã kiểm tra.",
    "WORKFLOW_REVIEW": "Bước AI đọc lại chưa chạy xong. Giáo viên đọc kỹ cả giáo án trước khi dạy.",
    "VALIDATOR_UNAVAILABLE": "Một bước kiểm tra tự động chưa chạy được. Giáo viên đọc kỹ lại giáo án.",
    "UNCOVERED_OBJECTIVE": "Có mục tiêu chưa được dạy hoặc luyện tập ở hoạt động nào.",
    "UNKNOWN_OBJECTIVE_ID": "Có hoạt động gắn với mục tiêu không nằm trong mục I. Mục tiêu.",
    "INVALID_CITATION": "Có nguồn SGK ghi chưa đúng. Giáo viên đối chiếu bảng nguồn với sách.",
    "CITATION_OUT_OF_SCOPE": "Có nguồn SGK thuộc bài khác.",
    "CITATION_NOT_FOUND": "Có nguồn SGK không tìm thấy trong sách.",
    "CITATION_PAGE_MISMATCH": "Có số trang SGK chưa khớp với sách.",
    "MISSING_CITATIONS": "Giáo án chưa ghi nguồn SGK.",
    "STIGMATIZING_LABEL": "Cách gọi nhóm học sinh chưa phù hợp. Nên dùng Hỗ trợ, Tiêu chuẩn, Mở rộng.",
    "MISSING_REQUIRED_TIER": "Phiếu bài tập thiếu một mức so với cách chia nhóm của lớp.",
    "MISSING_DIFFERENTIATED_ACTIVITY": "Chưa có phiếu bài tập riêng cho từng nhóm học sinh.",
    "MISSING_OBJECTIVES": "Giáo án chưa có mục tiêu.",
    "EMPTY_ACTIVITIES": "Giáo án chưa có hoạt động nào.",
}
# Remarks on how the plan is stored. A teacher can neither see nor change these.
_INTERNAL_RE = re.compile(r"VERIFICATION|TIER_DEFINITION|EXIT_TICKET_ANSWER_FORMAT|SHARED_CORE|LEARNING_GAP")
_ABOUT_ANSWER_RE = re.compile(r"đáp án|lời giải|\banswer|\bsolution", re.IGNORECASE)


def _tier_words(match: re.Match[str]) -> str:
    return f"mức {_TIER_CODES[match[1].lower()]}"


_PLAIN_WORDS = tuple(
    (re.compile(pattern, re.IGNORECASE), replacement)
    for pattern, replacement in (
        (r"\b(?:tier|tầng|mức)s?\s*['\"“]?(support|standard|extension)\b['\"”]?", _tier_words),
        (r"['\"“]?\b(support|standard|extension)\b['\"”]?(?:\s+tier)?", _tier_words),
        (r"\b(hỗ trợ|tiêu chuẩn|mở rộng)\s+tier\b", r"mức \1"),
        (r"(?:\bmục tiêu\s+)?\b[BC]\d{2}(?:_REV)?_O(\d+)\b", r"mục tiêu \1"),
        (r"(?:\bcâu(?: hỏi)?\s+)?\bET(\d+)\b", r"câu kiểm tra cuối giờ \1"),
        (r"\b(?:phần\s+)?teacher[_ ]actions?\b", "phần Giáo viên"),
        (r"\b(?:phần\s+)?student[_ ]actions?\b", "phần Học sinh"),
        (r"\b(?:phần\s+)?expected[_ ]product\b", "phần Sản phẩm"),
        (r"\b(?:phần\s+)?verification\b", "phần tính lại bằng phần mềm"),
        (r"\blearning[_ ]gaps?\b", "phần học sinh còn yếu"),
        (r"\bexit[_ ]tickets?\b", "câu kiểm tra cuối giờ"),
        (r"\bpivot[_ ]rules?\b", "phương án điều chỉnh"),
        (r"\bshared[_ ]core\b", "nhiệm vụ chung"),
        (r"\btiers?\b", "mức"),
        (r"['\"“]?\bremember\b['\"”]?", "Nhận biết"),
        (r"['\"“]?\bunderstand\b['\"”]?", "Thông hiểu"),
        (r"['\"“]?\bapply\b['\"”]?", "Vận dụng"),
        (r"['\"“]?\b(?:analyze|evaluate|create)\b['\"”]?", "Vận dụng cao"),
        (r"\bhints?\b", "gợi ý"),
        (r"\btasks?\b", "đề bài"),
        (r"\banswers?\b", "đáp án"),
        (r"\bactivit(?:y|ies)\b", "hoạt động"),
        (r"\bbuffer\b", "thời gian dự phòng"),
        (r"\bprofile\b", "thông tin lớp"),
        (r"\bCritic\b", "AI phản biện"),
        (r"\bSymPy\b", "phần mềm toán"),
    )
)
_ENGLISH_RE = re.compile(r"\b(?:the|which|and|with|states|exceeding|expects|uses|is|are)\b", re.IGNORECASE)
_FIELD_NAME_RE = re.compile(r"[A-Za-z]{2,}_[A-Za-z]|\w+\[\d+\]")


def _is_vietnamese(text: str) -> bool:
    words = re.findall(r"[^\W\d_]{2,}", text)
    marked = [word for word in words if re.search(r"[À-ỹđĐ]", word)]
    return bool(words) and len(marked) / len(words) >= 0.35 and not _ENGLISH_RE.search(text)


def _shorten(text: str, limit: int) -> str:
    """Cut at a word, and never inside a formula."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    if cut.count("$") % 2:
        cut = cut[: cut.rindex("$")]
    return f"{cut.rstrip(' ,;:(')}…"


def _plain_words(text: str, plan: LessonPlan) -> str:
    for pattern, replacement in _PLAIN_WORDS:
        text = pattern.sub(replacement, text)
    for position, activity in enumerate(plan.activities, start=1):
        text = re.sub(rf"(?:\bhoạt động\s+)?['\"“]?\b{re.escape(activity.id)}\b['\"”]?", f"hoạt động {position}", text, flags=re.I)
    return text


def _plain_sentence(detail: str, plan: LessonPlan) -> str:
    """Return the remark itself without the advice after it, or "" when a teacher could not read it."""
    remark = re.split(r"(?<=[.!?])\s+(?=[A-ZĐÀ-Ỹ])", detail.strip(), maxsplit=1)[0]
    if not _is_vietnamese(remark):
        return ""
    remark = _shorten(_plain_words(remark, plan), 220)
    if not remark or _FIELD_NAME_RE.search(re.sub(r"\$[^$]*\$", "", remark)):
        return ""
    return remark[0].upper() + remark[1:]


def _question_names(plan: LessonPlan) -> dict[str, str]:
    """Map a question ID such as "A3.support" to the words printed on the worksheet."""
    tiers = [tier.tier for activity in plan.activities for tier in activity.tiers]
    names = {
        f"{activity.id}.{tier.tier}": f"phiếu mức {_TIER_CODES[tier.tier]}"
        + (f" của hoạt động {position}" if tiers.count(tier.tier) > 1 else "")
        for position, activity in enumerate(plan.activities, start=1)
        for tier in activity.tiers
    }
    names.update({item.id: f"câu kiểm tra cuối giờ {number}" for number, item in enumerate(plan.exit_ticket, start=1)})
    return names


def _joined(names: Sequence[str]) -> str:
    """Join names the way they are read: "phiếu mức A, B và câu kiểm tra cuối giờ 1, 2"."""
    groups: dict[str, list[str]] = {}
    for name in dict.fromkeys(names):
        head, _, last = name.rpartition(" ")
        groups.setdefault(head, []).append(last)
    parts = [f"{head} {', '.join(lasts)}" for head, lasts in groups.items()]
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} và {parts[-1]}"


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _calculation_warning(detail: str) -> str:
    core = re.split(r"\s*(?:Cập nhật đáp án và verification|Tự giải lại đề trước khi sửa)", detail, maxsplit=1)[0]
    core = re.sub(r"\[('[^\[\]]*')\]", lambda match: "; ".join(re.findall(r"'([^']*)'", match[1])), core.strip())
    core = core.replace("đáp án khai báo", "đáp án đang ghi")
    return f"Phần mềm toán tính ra kết quả khác: {core}" if core else "Phần mềm toán tính ra kết quả khác với đáp án đang ghi."


def _arithmetic_warning(detail: str) -> str:
    match = re.match(r"Phép tính sai: (.+?) = (\S+), không phải (.+?)\. ", f"{detail} ", re.DOTALL)
    if not match:
        return f"Có thể có phép tính sai: {_shorten(detail, 220)}"
    expression, found, stated = (part.replace("*", " \\cdot ") for part in match.groups())
    return f"Một phép tính trong đáp án cần xem lại: ${expression}$ ra ${found}$, đáp án đang ghi ${stated}$."


def review_notes(plan: LessonPlan) -> tuple[list[str], list[str]]:
    """Return (what was checked, what the teacher should look at), most serious first."""
    names = _question_names(plan)
    wrong: list[str] = []
    unchecked: list[str] | None = None
    answers: list[str] = []
    others: list[str] = []
    codes: set[str] = set()
    level_places: list[str] = []
    has_level_remark = was_reviewed = False
    unreadable = 0

    for raw in plan.warnings:
        text = str(raw or "").strip()
        match = _CODE_RE.match(text)
        if not match:
            if text.casefold().startswith(_REVIEWED_NOTICES):
                was_reviewed = True
            elif text:
                others.append(_plain_words(text, plan))
            continue
        code, detail = match[1], text[match.end():].strip()
        codes.add(code)
        if code == "MATH_VERIFICATION_UNSUPPORTED":
            continue  # The note below names every worksheet that was not recomputed.
        if code == "ANSWER_INCORRECT":
            found = re.match(r"Giải lại câu (\S+) được: (.+?)\. Đáp án đang ghi không khớp", detail, re.DOTALL)
            place = names.get(found[1], "một câu") if found else "một câu"
            result = found[2].split("Người giải độc lập được:")[-1].strip() if found else ""
            if found:
                wrong.append(found[1])
            answers.append(
                f"{_capital(place)}: AI giải lại ra kết quả khác với đáp án đang ghi."
                + (f" Kết quả của AI: {_shorten(result, 200)}" if result and result != "kết quả khác" else "")
            )
        elif code == "ANSWER_NOT_CHECKED":
            unchecked = [name for name in names if re.search(rf"(?<![\w.]){re.escape(name)}(?!\w)", detail)]
        elif code == "MATH_VERIFICATION_FAILED":
            answers.append(_calculation_warning(detail))
        elif code == "ARITHMETIC_ERROR":
            answers.append(_arithmetic_warning(detail))
        elif code in _ANSWER_MESSAGES:
            answers.append(_ANSWER_MESSAGES[code])
        elif code == "SCOPE_KEYWORD_WARNING":
            keyword = re.search(r"từ khóa vượt chương trình '([^']+)'", detail)
            others.append(
                f"Có nhắc tới “{keyword[1]}”, học sinh chưa học phần này." if keyword
                else "Có thể có kiến thức học sinh chưa học."
            )
        elif code in _OTHER_MESSAGES:
            others.append(_OTHER_MESSAGES[code])
        elif re.search(r"không cần thay đổi|không có sai lệch", detail, re.IGNORECASE):
            continue  # The reviewer looked at this part and found it right.
        elif "BLOOM" in code or "bloom_level" in detail:
            has_level_remark = True
            level_places += [name for key, name in names.items() if re.search(rf"\b{re.escape(key.split('.')[-1])}\b", detail, re.I)]
        else:
            remark = "" if _INTERNAL_RE.search(code) else _plain_sentence(detail, plan)
            if remark:
                (answers if _ABOUT_ANSWER_RE.search(remark) else others).append(remark)
            elif code == "FORBIDDEN_CONCEPT":
                others.append("Có kiến thức học sinh chưa được học.")
            elif _ABOUT_ANSWER_RE.search(f"{code} {detail}"):
                answers.append("AI có góp ý về một đáp án. Giáo viên đọc lại đáp án của các phiếu trước khi dùng.")
            elif "GROUP" in code:
                others.append("Số học sinh trong các nhóm có thể chưa khớp với sĩ số lớp.")
            elif code.startswith("TIME"):
                others.append("Số phút ghi trong giáo án có thể chưa khớp nhau.")
            else:
                unreadable += 1

    if has_level_remark:
        where = f" ở {_joined(level_places)}" if level_places else ""
        others.append(f"AI có góp ý về mức độ của câu hỏi{where}. Giáo viên xem mức đó có hợp với học sinh không.")
    if unreadable:
        others.append(f"AI còn {unreadable} góp ý khác, xem ở phần Kết quả kiểm tra trên trang web.")

    checked: list[str] = []
    # Without the list of unchecked answers, only a finished review shows that every answer was solved again.
    was_cut_off = any(code.startswith(("WORKFLOW_", "VALIDATOR_UNAVAILABLE")) for code in codes)
    is_reviewed = plan.review_status == "VERIFIED" or (
        plan.review_status == "NEEDS_REVIEW" and (unchecked is not None or (was_reviewed and not was_cut_off))
    )
    question_ids = [question.id for question in plan_questions(plan)]
    solved = [names[key] for key in question_ids if key not in (*(unchecked or ()), *wrong)] if is_reviewed else []
    if solved:
        checked.append(f"AI giải lại và ra đúng đáp án đang ghi ở {_joined(solved)}.")
    elif question_ids and (was_cut_off or plan.review_status == "DRAFT"):
        answers.append("AI chưa giải lại đáp án của bản này. Giáo viên tự giải lại các câu trước khi in phiếu.")
    not_solved = [names[key] for key in unchecked or () if key not in wrong]
    if not_solved:
        answers.append(f"Chưa kiểm lại được đáp án ở {_joined(not_solved)}. Giáo viên tự giải lại.")

    results = {f"{result.activity_id}.{result.tier}": result.status for result in verify_plan_math(plan)}
    computed = [names[key] for key in names if results.get(key) == "PASS"]
    if computed:
        checked.append(f"Phần mềm toán tính lại một câu ở {'mỗi ' if len(computed) > 1 else ''}{_joined(computed)}, kết quả khớp đáp án.")
    left = [names[key] for key in names if results.get(key) not in ("PASS", "FAIL")]
    if left:
        answers.append(f"Phần mềm toán chưa kiểm lại {_joined(left)}. Giáo viên giải nhanh các câu có tính toán ở đó.")
    elif question_ids:
        answers.append("Phần mềm toán mới tính lại một câu ở mỗi phiếu. Giáo viên soát nhanh các câu còn lại.")
    else:
        answers.append("Chưa có câu nào được kiểm tra tự động. Giáo viên tự soát toàn bộ đáp án.")
    if plan.review_status == "DRAFT" and not plan.warnings:
        others.insert(0, "Đây là bản nháp chưa qua kiểm định.")
    return checked, list(dict.fromkeys([*answers, *others]))
