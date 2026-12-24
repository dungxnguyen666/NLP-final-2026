"""Reject obvious personal data before it reaches an external LLM or local storage.

The product only needs class-level information. These patterns catch phone numbers, e-mail addresses,
12-digit citizen IDs and full Vietnamese names. They cannot catch every nickname or first name,
so the UI must still ask teachers not to enter student identities.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from unicodedata import normalize

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# The second digit rules out decimals such as 0.25 while "[\d.,]" avoids matching inside longer numbers.
_PHONE_RE = re.compile(r"(?<![\w.,])(?:\+?84[ .-]?|0)[35789](?:[ .-]?\d){8}(?!\d)")
_CITIZEN_ID_RE = re.compile(r"(?<![\w.,])0\d{11}(?!\d)")

_SURNAMES = (
    "Nguyễn|Trần|Lê|Phạm|Hoàng|Huỳnh|Phan|Vũ|Võ|Đặng|Bùi|Đỗ|Hồ|Ngô|Dương|Lý|Đào|Đinh|Đoàn|Trịnh|Mai|Trương|Lâm|Cao|Tạ"
)
# Built from Unicode case data: a range such as "À-Ỵ" would also match lowercase Vietnamese letters.
_LETTERS = [chr(code) for code in (*range(0x41, 0x250), *range(0x1EA0, 0x1EFA)) if chr(code).isalpha()]
_UPPER = "".join(char for char in _LETTERS if char.isupper())
_LOWER = "".join(char for char in _LETTERS if char.islower())
_CAP_WORD = rf"[{_UPPER}][{_LOWER}]*"
_FULL_NAME_RE = re.compile(rf"(?<!\w)(?:{_SURNAMES})(?:\s+{_CAP_WORD}){{2,3}}(?!\w)")
_ADDRESSED_NAME_RE = re.compile(
    rf"(?<!\w)(?:[Ee]m|[Bb]ạn|[Hh]ọc sinh|HS|[Cc]háu)\s+(?:{_SURNAMES})(?:\s+{_CAP_WORD}){{1,3}}(?!\w)"
)
_INSTITUTION_PREFIX_RE = re.compile(
    r"(?:trường|thpt|thcs|đường|phố|tp\.?|quận|huyện|xã|phường|tỉnh)\s*$", re.IGNORECASE
)
_PUBLIC_NAMES = frozenset({"Hồ Chí Minh"})


def find_personal_data(text: str | None) -> list[str]:
    """Return the kinds of personal data found in ``text`` (empty when it looks safe)."""
    value = normalize("NFC", text or "")
    kinds: list[str] = []
    if _EMAIL_RE.search(value):
        kinds.append("địa chỉ email")
    if _CITIZEN_ID_RE.search(value):
        kinds.append("số căn cước")
    elif _PHONE_RE.search(value):
        kinds.append("số điện thoại")
    names = [
        match for match in _FULL_NAME_RE.finditer(value)
        if match.group(0) not in _PUBLIC_NAMES and not _INSTITUTION_PREFIX_RE.search(value[: match.start()])
    ]
    if names or _ADDRESSED_NAME_RE.search(value):
        kinds.append("họ tên người")
    return kinds


def personal_data_message(texts: Iterable[str | None]) -> str | None:
    """Return a Vietnamese rejection message, without echoing the data, or None when all texts are safe."""
    kinds = list(dict.fromkeys(kind for text in texts for kind in find_personal_data(text)))
    if not kinds:
        return None
    return (
        f"Nội dung có vẻ chứa thông tin cá nhân ({', '.join(kinds)}). "
        "Hãy chỉ mô tả ở cấp lớp, ví dụ \"nhiều em nhầm dấu khi tính đỉnh parabol\", rồi gửi lại."
    )
