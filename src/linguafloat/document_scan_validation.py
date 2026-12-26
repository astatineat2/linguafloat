"""Shared scan validation and font-aware equivalents for printed glyphs."""
from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
import re
from typing import TYPE_CHECKING

from .document_core import DocumentError

if TYPE_CHECKING:
    from .document_scan_ir import InlineMathCrop, ScanBlock


_SCAN_SUPERSCRIPT_RUN = re.compile(r"[\u00b9\u00b2\u00b3\u2070\u2074-\u2079\u207a\u207b]+")
_SCAN_SUPERSCRIPT_ASCII = str.maketrans("\u00b9\u00b2\u00b3\u2070\u2074\u2075\u2076\u2077\u2078\u2079\u207a\u207b", "1230456789+-")
_SCAN_COMPAT_GLYPHS = {
    "\u2206": "\u0394",  # ∆ (increment) -> Δ (Greek Delta)
    "\u2212": "-",       # − (math minus) -> ASCII hyphen-minus
    "\u00b5": "\u03bc",  # µ (micro sign) -> μ (Greek mu)
    "\u2243": "\u2248",  # ≃ -> ≈
    "\u2010": "-",
    "\u2011": "-",
    "\u200b": "",
    "\ufeff": "",
    "\u27e8": "\u3008",  # ⟨ -> 〈
    "\u27e9": "\u3009",  # ⟩ -> 〉
    "\u2080": "0", "\u2081": "1", "\u2082": "2", "\u2083": "3", "\u2084": "4",
    "\u2085": "5", "\u2086": "6", "\u2087": "7", "\u2088": "8", "\u2089": "9",
}


def normalize_scan_glyphs(text: str, font=None, *, preserve_superscripts=False, scripts_fallback=False) -> str:
    """Replace only glyphs missing from the built-in scan font with visually equivalent ones it supports.

    scripts_fallback：调用方能用备用字体绘制时，保留上标和下标数字，不改写成 ^5 或普通数字。
    """
    if font is None:
        import pymupdf as fitz
        font = fitz.Font("china-s")

    def _fix_sup_run(m):
        run = m[0]
        if all(font.has_glyph(ord(c)) for c in run):
            return run
        if scripts_fallback and all(font.has_glyph(ord(c), fallback=True) for c in run):
            return run
        rep = "^" + run.translate(_SCAN_SUPERSCRIPT_ASCII)
        if not all(font.has_glyph(ord(r)) for r in rep):
            return run
        if m.end() < len(m.string) and '0' <= m.string[m.end()] <= '9':
            return rep + " "
        return rep

    if not preserve_superscripts:
        text = _SCAN_SUPERSCRIPT_RUN.sub(_fix_sup_run, text)
    out = []
    for ch in text:
        if ch.isspace() or font.has_glyph(ord(ch)):
            out.append(ch)
            continue
        rep = _SCAN_COMPAT_GLYPHS.get(ch)
        if scripts_fallback and "\u2080" <= ch <= "\u2089" and font.has_glyph(ord(ch), fallback=True):
            rep = None
        if rep is not None and all(font.has_glyph(ord(r)) for r in rep):
            out.append(rep)
        else:
            out.append(ch)
    return "".join(out)


def describe_numeric_mismatch(source: str, translation: str) -> str:
    """Explain printed number counts only. Acceptance always belongs to assess()."""
    from linguafloat.document_quantities import numbers
    before, after = numbers(source), numbers(translation)
    differences = []
    for label, delta in (('多出', after - before), ('缺失', before - after)):
        for key in sorted(delta):
            value, percent = key
            token = f"{value}{'%' if percent else ''}"
            differences.append(f'{label} {token}（原文 {before[key]} 次，译文 {after[key]} 次）')
    return '，'.join(differences)


def check_ellipsis(source: str, translation: str):
    """模型看不懂残缺文字时会用省略号带过；原文没有的省略号一律退回重译。"""
    from linguafloat.document_scientific import added_ellipsis
    if added_ellipsis(source, translation):
        raise DocumentError('译文用省略号代替了没有译出的内容，请把该处完整译出，不得添加省略号')


def validate_scan_values(source: str, translation: str) -> str:
    from linguafloat.document_quantities import assess
    error, review = assess(source, translation)
    if error:
        raise DocumentError(f'图表说明或字段的数值校验失败：{error}，整组保留原文')
    check_ellipsis(source, translation)
    return review


def canonical(s):
    return ' '.join(s.replace('℃', '°C').split())


_LINKAGE = re.compile(r'[αβ]\s*[-‐‑–]\s*[1-9]\s*[,，]\s*[1-9](?!\d)')
_LENGTH = r'(?<![\d.])\d+(?:\.\d+)?\s*(?:mm|cm|[μµ]m|nm|m)(?![A-Za-z])'
_DIMENSION = re.compile(_LENGTH + r'\s*×\s*' + _LENGTH)
_MICRON = re.compile(r'(?<![\d.])\d+(?:\.\d+)?\s*[μµ]m(?![A-Za-z])')
INLINE_NOTATION_PATTERNS = (_LINKAGE, _DIMENSION, _MICRON)


def linkage_signature(text):
    text = text.translate(str.maketrans('‐‑–，', '---,'))
    return (Counter(re.sub(r'\s+', '', m) for m in _LINKAGE.findall(text)),
            Counter(re.findall(r'(?<![A-Za-z])([DL])\s*-(?=\s*[A-Za-z\u3400-\u9fff])', text)))


def validate_inline_notation(source: str, target: str):
    if canonical(source).casefold() == canonical(target).casefold():
        raise DocumentError('扫描正文以原文返回，未作为译文接受')
    validate_scan_values(source, target)
    if linkage_signature(source) != linkage_signature(target):
        raise DocumentError('译文中的连接位点或 D/L 构型与扫描原行不一致')

    def measures(pattern, text):
        return Counter(re.sub(r'\s+', '', m.replace('µ','μ')) for m in pattern.findall(text))

    if any(measures(pattern, source) != measures(pattern, target) for pattern in (_DIMENSION, _MICRON)):
        raise DocumentError('扫描原文与译文的尺寸或单位不同')


def validate_block(source: str, target: str):
    validate_scan_values(source, target)

    def signature(s):
        s=canonical(s).translate(str.maketrans('（）％','()%'))
        return (Counter(re.findall(r'(?<![A-Za-z])[A-Z][A-Z][A-Za-z\d]*(?![A-Za-z])',s)),
                Counter(re.findall(r'(?:[A-Z]\s*\(\s*)?\d+(?:\.\d+)?\s*±\s*\d+(?:\.\d+)?',s.replace(' ',''))),
                Counter(re.findall(r'[⁰¹²³⁴⁵⁶⁷⁸⁹]+[A-Za-z]+|°C|×',s)))
    if signature(source) != signature(target):
        raise DocumentError('扫描段落的科学标识、量纲或误差对应关系发生变化，未回填')


MATH_TOKEN_RE = re.compile(r"\[MATH_\d{3,}\]")
_BROKEN_MATH = re.compile(
    r"(?:[\[［【]\s*math(?=[\s_＿\d\-\]］】])\s*[_＿\- ]?\s*|math[_＿])[\w.]*[\]］】]?", re.I | re.ASCII)
_ROMAN_CAPTION = re.compile(r"^\s*(?:fig(?:ure)?\.?|table)\s+([IVXLCDM]+)\b", re.I)


def validate_math_placeholders(source_text: str, translated_text: str,
                               inline_maths: Sequence[InlineMathCrop]) -> tuple[bool, dict]:
    """IDs may move, but every occurrence must still have exactly one source crop."""
    expected = Counter(MATH_TOKEN_RE.findall(source_text))
    registered = Counter(m.id for m in inline_maths)
    actual = Counter(MATH_TOKEN_RE.findall(translated_text))
    errors = {}
    for label, diff in (("原文未注册", expected - registered), ("原文缺失", registered - expected),
                        ("译文缺失", expected - actual), ("译文多出或重复", actual - expected)):
        if diff:
            errors[label] = list(diff.elements())
    for label, text in (("原文", source_text), ("译文", translated_text)):
        broken = _BROKEN_MATH.findall(MATH_TOKEN_RE.sub(" ", text))
        if broken:
            errors[label + "占位符格式错误"] = broken
    return not errors, errors


def validate_math_placeholders_text(source_text: str, translated_text: str,
                                    inline_maths: Sequence[InlineMathCrop]) -> tuple[bool, str]:
    """Preserve the original reflow API and correction-prompt wording."""
    valid, errors = validate_math_placeholders(source_text, translated_text, inline_maths)
    return valid, "；".join(label + " " + "、".join(tokens) for label, tokens in errors.items())


def _quantity_text(text: str) -> str:
    """Mask opaque crop IDs and keep exponent notation intact for assess()."""
    text = MATH_TOKEN_RE.sub(" ", text)
    if any(char in _SCAN_COMPAT_GLYPHS for char in text):
        return normalize_scan_glyphs(text, preserve_superscripts=True)
    return text


def validate_scan_translation(block: ScanBlock, translated_text: str) -> tuple[bool, str]:
    """Return a review note on success, or the original retry instruction on rejection."""
    if not isinstance(translated_text, str) or not translated_text.strip():
        return False, "译文为空，请完整翻译。"
    valid, diff = validate_math_placeholders_text(block.source_text, translated_text, block.inline_maths)
    if not valid:
        return False, f"公式占位符校验失败，{diff}。仅使用原有标记，每个按原文次数保留。"
    before = _quantity_text(block.source_text)
    after = _quantity_text(translated_text)
    try:
        review = validate_scan_values(before, after)
    except DocumentError as exc:
        detail = describe_numeric_mismatch(before, after) or str(exc)
        return False, f"数值校验失败，{detail}。请逐项保留数值、单位、界限及对应对象。"
    if block.kind == "caption" and (match := _ROMAN_CAPTION.match(before)):
        if not re.search(rf"(?<![A-Za-z]){match[1]}(?![A-Za-z])", after, re.I):
            return False, f"请保留图表编号 {match[1]}。"
    return True, review
