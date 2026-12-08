"""Textbook question answering with source citations (TV1 interface + demo handler)."""

from __future__ import annotations

from unicodedata import normalize

from .graph import LESSON_SOURCE
from .schemas import ChatAnswer, RetrievedContext


def answer_qa(
    question: str,
    *,
    lesson_id: str | None = None,
    context: RetrievedContext | None = None,
) -> ChatAnswer:
    """Answer a textbook question with verified citations or abstain when unsupported."""
    raise NotImplementedError("TV1 (feat/data-rag) implements answer_qa.")


def answer_demo_question(text: str) -> dict[str, str | None]:
    """Curated B16 Q&A handler used by the interactive demo API."""
    question = "".join(
        character for character in normalize("NFD", text.lower().replace("đ", "d"))
        if character.isascii()
    )
    if any(term in question for term in ("dinh", "truc doi xung")):
        answer = (
            "Với y = ax² + bx + c (a ≠ 0), hoành độ đỉnh là x = −b/(2a). "
            "Thay giá trị đó vào hàm để tìm tung độ đỉnh. Trục đối xứng là đường thẳng x = −b/(2a)."
        )
    elif any(term in question for term in ("chieu mo", "mo len", "mo xuong", "he so a")):
        answer = "Parabol mở lên khi a > 0 và mở xuống khi a < 0. Hệ số a phải khác 0."
    elif any(term in question for term in ("bac hai", "parabol")):
        answer = "Hàm số bậc hai có dạng y = ax² + bx + c với a ≠ 0. Đồ thị của hàm là một parabol."
    else:
        return {
            "text": "Học liệu demo chưa đủ để trả lời câu này. Bạn có thể hỏi về đỉnh, trục đối xứng hoặc chiều mở của parabol.",
            "source": None,
        }
    return {"text": answer, "source": f"Chủ đề tham chiếu · {LESSON_SOURCE}"}
