"""Pure-Python LaTeX normalization and Word OMML (<m:oMath>) converter for DOCX exports."""

from __future__ import annotations

import logging
import re
from functools import lru_cache

from lxml import etree

logger = logging.getLogger(__name__)

MATH_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_M = f"{{{MATH_NS}}}"
_W = f"{{{WORD_NS}}}"

_DROPPED_BACKSLASH_RE = re.compile(
    r"(?<!\\)\b(sqrt(?=\s*[\[{])|(?:d|t)?frac(?=\s*\{)|(?:overline|bar|mathbb|binom)(?=\s*\{))"
)
_BARE_MATHBB_RE = re.compile(r"\\mathbb\s+([A-Z])")
_BARE_BAR_RE = re.compile(r"\\bar\s+([A-Za-z])")
_BARE_GREEK_RE = re.compile(r"(?<!\\)\b(Delta|Omega)\b")
_RAW_LATEX_LEAK_RE = re.compile(r"\\(?:frac|dfrac|tfrac|sqrt|binom|begin|end)\b")

_UNICODE_TO_LATEX: tuple[tuple[str, str], ...] = (
    ("≥", r"\ge "),
    ("≤", r"\le "),
    ("≠", r"\ne "),
    ("±", r"\pm "),
    ("×", r"\times "),
    ("·", r"\cdot "),
    ("∞", r"\infty "),
    ("Δ", r"\Delta "),
    ("Ω", r"\Omega "),
    ("π", r"\pi "),
    ("∈", r"\in "),
    ("∉", r"\notin "),
    ("∀", r"\forall "),
    ("∃", r"\exists "),
    ("∅", r"\varnothing "),
    ("∪", r"\cup "),
    ("∩", r"\cap "),
    ("⊂", r"\subset "),
    ("⊆", r"\subseteq "),
    ("⇒", r"\Rightarrow "),
    ("⇔", r"\Leftrightarrow "),
    ("→", r"\to "),
    ("ℝ", r"\mathbb{R}"),
    ("ℕ", r"\mathbb{N}"),
    ("ℤ", r"\mathbb{Z}"),
    ("ℚ", r"\mathbb{Q}"),
    ("½", r"\frac{1}{2}"),
    ("¼", r"\frac{1}{4}"),
    ("¾", r"\frac{3}{4}"),
    ("\u2212", "-"),
)


_BARE_PAREN_SQRT_RE = re.compile(r"(?<![A-Za-z0-9_])\\?sqrt\s*\(")


def replace_paren_sqrt_to_latex(expr: str) -> str:
    """Convert balanced ASCII ``sqrt(...)`` (and ``\\sqrt(...)``) into ``\\sqrt{...}``."""
    if not expr or "sqrt" not in expr:
        return expr
    out: list[str] = []
    pos = 0
    n = len(expr)
    while pos < n:
        match = _BARE_PAREN_SQRT_RE.search(expr, pos)
        if not match:
            out.append(expr[pos:])
            break
        out.append(expr[pos : match.start()])
        open_idx = match.end() - 1
        depth = 0
        close_idx = -1
        for i in range(open_idx, n):
            ch = expr[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    close_idx = i
                    break
        if close_idx == -1:
            # Unmatched parenthesis: leave untouched safely.
            out.append(expr[match.start() : match.end()])
            pos = match.end()
            continue
        inner = replace_paren_sqrt_to_latex(expr[open_idx + 1 : close_idx])
        out.append(f"\\sqrt{{{inner}}}")
        pos = close_idx + 1
    return "".join(out)


def prepare_latex_for_typeset(expr: str) -> str:
    """Repair common LLM LaTeX quirks before feeding math to OMML or KaTeX.

    Shared by both DOCX OMML conversion and PDF KaTeX rendering so both engines
    receive clean, canonical LaTeX commands.
    """
    cleaned = (expr or "").strip()
    if not cleaned:
        return ""
    cleaned = replace_paren_sqrt_to_latex(cleaned)
    cleaned = _DROPPED_BACKSLASH_RE.sub(r"\\\1", cleaned)
    cleaned = _BARE_MATHBB_RE.sub(r"\\mathbb{\1}", cleaned)
    cleaned = _BARE_BAR_RE.sub(r"\\bar{\1}", cleaned)
    cleaned = _BARE_GREEK_RE.sub(r"\\\1", cleaned)
    for src, target in _UNICODE_TO_LATEX:
        if src in cleaned:
            cleaned = cleaned.replace(src, target)
    return cleaned.strip()


def _ensure_math_run_properties(
    omath: etree._Element,
    *,
    bold: bool = False,
    italic: bool = False,
) -> None:
    """Ensure valid OOXML CT_R ordering (<m:rPr>, <w:rPr>, <m:t>) with Cambria Math."""
    for mr in omath.iter(f"{_M}r"):
        mr_pr = mr.find(f"{_M}rPr")
        wr_pr = mr.find(f"{_W}rPr")
        if wr_pr is None:
            wr_pr = etree.Element(f"{_W}rPr")
            insert_idx = 1 if mr_pr is not None and len(mr) > 0 and mr[0] is mr_pr else 0
            mr.insert(insert_idx, wr_pr)
        rfonts = wr_pr.find(f"{_W}rFonts")
        if rfonts is None:
            rfonts = etree.Element(f"{_W}rFonts")
            wr_pr.insert(0, rfonts)
        rfonts.set(f"{_W}ascii", "Cambria Math")
        rfonts.set(f"{_W}hAnsi", "Cambria Math")
        if bold and wr_pr.find(f"{_W}b") is None:
            etree.SubElement(wr_pr, f"{_W}b")
        if italic and wr_pr.find(f"{_W}i") is None:
            etree.SubElement(wr_pr, f"{_W}i")


def _extract_omath_element(omml_raw: str) -> etree._Element | None:
    """Parse raw mathml2omml output into a standalone <m:oMath> element."""
    wrapper = f'<root xmlns:m="{MATH_NS}" xmlns:w="{WORD_NS}">{omml_raw}</root>'
    root = etree.fromstring(wrapper.encode("utf-8"))
    if len(root) == 1 and root[0].tag == f"{_M}oMath":
        return root[0]
    if len(root) == 1 and root[0].tag == f"{_M}oMathPara":
        inner = root[0].find(f"{_M}oMath")
        if inner is not None:
            return inner
    if len(root) == 0:
        return None
    omath = etree.Element(f"{_M}oMath", nsmap={"m": MATH_NS, "w": WORD_NS})
    for child in list(root):
        omath.append(child)
    return omath


@lru_cache(maxsize=512)
def _convert_latex_to_omml_xml(
    expr: str,
    *,
    display: bool,
    bold: bool,
    italic: bool,
) -> str | None:
    """Convert a LaTeX math string to cached OMML XML string, or None on failure."""
    tex = prepare_latex_for_typeset(expr)
    if not tex:
        return None
    try:
        import latex2mathml.converter
        import mathml2omml

        mathml = latex2mathml.converter.convert(tex)
        omml_raw = mathml2omml.convert(mathml)
        if not omml_raw or not omml_raw.strip():
            return None
        omath = _extract_omath_element(omml_raw)
        if omath is None:
            return None
        mt_texts = [t.text or "" for t in omath.iter(f"{_M}t")]
        joined_text = "".join(mt_texts)
        if not joined_text.strip():
            return None
        if _RAW_LATEX_LEAK_RE.search(joined_text):
            return None
        _ensure_math_run_properties(omath, bold=bold, italic=italic)
        # Ensure namespace declarations are preserved on the serialized root element.
        if display:
            para = etree.Element(f"{_M}oMathPara", nsmap={"m": MATH_NS, "w": WORD_NS})
            para.append(omath)
            target = para
        else:
            # Re-wrap with explicit nsmap so standalone serialization carries xmlns:m & xmlns:w.
            if "m" not in omath.nsmap or "w" not in omath.nsmap:
                wrapped = etree.Element(f"{_M}oMath", nsmap={"m": MATH_NS, "w": WORD_NS})
                for k, v in omath.attrib.items():
                    wrapped.set(k, v)
                for child in list(omath):
                    wrapped.append(child)
                target = wrapped
            else:
                target = omath
        return etree.tostring(target, encoding="unicode")
    except Exception as exc:
        logger.debug("OMML conversion fallback for %r: %s", expr, exc)
        return None


def latex_to_omml_element(
    expr: str,
    *,
    display: bool = False,
    bold: bool = False,
    italic: bool = False,
) -> etree._Element | None:
    """Return a fresh lxml OMML element (<m:oMath> or <m:oMathPara>), or None on failure."""
    xml_str = _convert_latex_to_omml_xml(expr, display=display, bold=bold, italic=italic)
    if xml_str is None:
        return None
    try:
        return etree.fromstring(xml_str.encode("utf-8"))
    except Exception:
        return None
