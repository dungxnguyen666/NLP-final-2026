"""Compare plan text with text extracted from exported files."""

import re


def shown(text: str) -> str:
    """Text as extracted from DOCX/PDF, where x^2 is a superscript without its caret and <= is printed as ≤."""
    return text.replace("^", "").replace("<=", "≤").replace(">=", "≥").replace("!=", "≠")


def is_hidden(value: str, *texts: str) -> bool:
    """Check that a teacher-only value is absent: as written, as typeset, and when XML tags split it into runs."""
    haystacks = [form for text in texts for form in (text, re.sub(r"<[^>]+>", "", text))]
    return all(form not in text for form in (value, shown(value)) for text in haystacks)
