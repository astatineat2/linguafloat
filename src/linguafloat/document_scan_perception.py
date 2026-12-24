"""Offline page perception over positioned OCR and DocLayout predictions.

Detector inputs are RGB at 300 dpi. Detector boxes can use PDF points or the
input image's pixels (one unit per call). All public IR geometry is in points.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from itertools import count
import re
from statistics import mean, median
from typing import Protocol

import cv2
import numpy as np
import pymupdf as fitz

from .document_scan_ir import (
    BBox, InlineMathCrop, ScanBlock, ScanPageIR, render_opaque_crop, render_transparent_crop,
)
from .document_scan_layout import join_ocr_lines

Detector = Callable[[np.ndarray], list[BBox]]
_SCALE = 300 / 72


class ScanPerceptionBackend(Protocol):
    def extract_page(self, page, ocr_lines: list[dict], doclayout_areas: list[dict], *,
                     page_number: int = 0, reference_boxes: Sequence[BBox] = (),
                     mfd_detector: Detector | None = None) -> ScanPageIR: ...


_PLATES = {"figure": "figure", "table": "table", "isolate_formula": "display_equation",
           "display_equation": "display_equation"}
_LABEL = r"(?:fig(?:ure)?\.?|table)\s*(?:\d+[a-z]?|[ivxlcdm]+)\b"
_CAPTION = re.compile(rf"^{_LABEL}", re.I)
_PROSE_REFERENCE = re.compile(
    rf"^{_LABEL}(?:\([a-z]\))?(?:\s+and\s+{_LABEL})?\s+"
    r"(?:shows?|lists?|gives?|presents?|illustrates?|summarizes?|is|was)\b", re.I)
_CAP_LABELS = {"caption", "figure_caption", "table_caption", "formula_caption"}
_NUMBER = re.compile(r"\(\d+[a-z]?\)$", re.I)
_PREFIX = re.compile(r"^([IVXLCDM]+|[A-Za-z]|\d+(?:\.\d+)*)[.)]?\s+(?=\S)")
_PAGE = re.compile(r"\d{1,4}|[ivxlcdm]+", re.I)
_TRAILING = re.compile(r"(?:\s*[.·…]{2,}\s*|\s+)(\d{1,4}|[ivxlcdm]+)$", re.I)
_END = re.compile(r"""[.!?]["'”’)]*$""")


def _union(rects):
    box = fitz.Rect()
    for r in rects:
        box |= r
    return box


def _cy(r):
    return (r.y0 + r.y1) / 2


def _cx(r):
    return (r.x0 + r.x1) / 2


def _covers(a, b):
    area = b.get_area()
    return area > 0 and (a & b).get_area() >= area * .5


@dataclass
class _Item:
    box: fitz.Rect
    kind: str
    lines: list[dict] = field(default_factory=list)
    area: dict = field(default_factory=dict)
    col: int = 0
    number: str = ""
    level: int = 0
    # Source rows retained for provenance only (plate interiors, separate page numbers).
    auxiliary: list[dict] = field(default_factory=list)
    continues: bool = False  # 接着上一行说的图表引用，不是新图注

    @property
    def text(self):
        return self.lines[0]["text"] if self.lines else ""

    def append(self, other):
        self.lines.extend(other.lines)
        self.auxiliary.extend(other.auxiliary)
        self.box |= other.box


def _display(text):
    # Require mathematical evidence. A prose citation ending in (13) is not an equation.
    expr = _NUMBER.sub("", text).strip()
    return (bool(re.search(r"[=∑∫√≤≥≡≈±_^α-ωΑ-Ω+−/²³]", expr))
            and not re.search(r"[a-zA-Z]{5,}|\b[A-Za-z]{2,}\s+[A-Za-z]{2,}\b", expr))


def _same_row(a, b):
    return abs(_cy(a)-_cy(b)) <= .43 * max(a.height, b.height)


def _pair_equations(items, width):
    for tag in list(items):
        if tag.kind not in ("paragraph", "caption") or not _NUMBER.fullmatch(tag.text):
            continue
        candidates = [i for i in items if i.box.x1 < tag.box.x0 and _same_row(i.box, tag.box)
                      and (i.kind == "display_equation" or
                           (i.kind == "paragraph" and _display(i.text)))]
        if candidates:
            eq = max(candidates, key=lambda i: i.box.x1)
            if tag.box.x0 - eq.box.x1 > width * .025 or eq.kind == "display_equation":
                eq.kind = "display_equation"
                eq.append(tag)
                items.remove(tag)


def _join_references(items):
    """句中换行后以 Fig. 62 / Table IX 开头的行是正文引用，不是新图注。"""
    for item in items:
        if item.kind != "caption" or not item.area or not _CAPTION.match(item.text) or re.match(r"FIG|TABLE", item.text):
            continue
        h = item.box.height
        above = [p for p in items if p is not item and p.area is item.area and p.kind in ("paragraph", "caption")
                 and .45*h < _cy(item.box)-_cy(p.box) <= 1.65*h and abs(p.box.x0-item.box.x0) < 2.3*h]
        if above and not _END.search(max(above, key=lambda p: p.box.x1).text):
            item.continues = True
            if item.area.get("label") not in _CAP_LABELS:
                item.kind = "paragraph"


def _classify(page, lines, areas, refs):
    width, height = page.rect.width, page.rect.height
    plates = [_Item(fitz.Rect(a["box"]), _PLATES[a["label"]], area=a)
              for a in areas if a["label"] in _PLATES]
    labels = [(fitz.Rect(a["box"]), a) for a in areas if a["label"] not in _PLATES]
    items = []
    for line in lines:
        r, text = fitz.Rect(line["box"]), line["text"]
        owners = [a for box, a in labels if _covers(box, r)]
        owner = max(owners, key=lambda a: (a["label"] in _CAP_LABELS, a.get("confidence", 0)),
                    default={})
        label = owner.get("label")
        if label == "abandon" or (_cy(r) < .04*height or _cy(r) > .96*height) and label != "title":
            kind = "header_footer"
        elif any(_covers(ref, r) for ref in refs):
            kind = "reference_block"
        elif label in _CAP_LABELS or (_CAPTION.match(text) and not _PROSE_REFERENCE.match(text)):
            kind = "caption"
        elif label in ("footnote", "table_footnote", "figure_footnote"):
            kind = "footnote"
        elif label == "title":
            kind = "title" if r.y0 < .2*height and r.width > .3*width else "heading"
        elif label == "heading" or text.upper() == "CONTENTS":
            kind = "heading"
        elif _NUMBER.search(text) and not text.endswith("(0)") and _display(text) and r.x1 > width*.4:
            # 公式不会编号为 0，χ₀(0) 末尾的括号是自变量。
            kind = "display_equation"
        else:
            kind = "paragraph"
        items.append(_Item(r, kind, [line], owner))

    _join_references(items)
    # A loose plate detection often starts above a table's actual first rule.
    # Reserve caption lines before suppressing any OCR internal to the plate.
    for plate in plates:
        inside = sorted([i for i in items if _covers(plate.box, i.box)],
                        key=lambda i: (i.box.y0, i.box.x0))
        previous = next((i for i in items if inside and i.kind == "caption"
                         and i.box.y0 < plate.box.y0 and _can_continue(i, inside[0])), None)
        for i in inside:
            if (previous and previous.kind == "caption" and i.kind == "paragraph"
                    and _can_continue(previous, i) and not _END.search(previous.text)
                    and abs(previous.box.x0-i.box.x0) < i.box.height):
                i.kind = "caption"
            if i.kind in ("caption", "footnote"):
                if _cy(i.box) < _cy(plate.box):
                    plate.box.y0 = max(plate.box.y0, i.box.y1)
                else:
                    plate.box.y1 = min(plate.box.y1, i.box.y0)
            previous = i
        for i in inside:
            if i.kind not in ("caption", "footnote", "header_footer", "reference_block") and _covers(plate.box, i.box):
                plate.auxiliary.extend(i.lines)
                plate.auxiliary.extend(i.auxiliary)
                items.remove(i)
        if not (plate.box & page.rect).is_empty and not any(_covers(ref, plate.box) for ref in refs):
            items.append(plate)
    _pair_equations(items, width)
    return items


def _columns(items, page_rect):
    """Find supported whitespace near the centre, excluding TOC page-number strips."""
    w = page_rect.width
    rows = [i.box for i in items if i.kind != "header_footer"
            and (i.box.width >= .075*w or i.box.height > .2*page_rect.height)
            and not _PAGE.fullmatch(i.text)]
    left = [r for r in rows if r.x1 <= .57*w and _cx(r) < .43*w]
    right = [r for r in rows if r.x0 >= .43*w and _cx(r) > .57*w]
    pairs = [(l, r) for l in left for r in right if l.x1 + .012*w <= r.x0
             and min(l.y1, r.y1) >= max(l.y0, r.y0) - max(l.height, r.height)*.5]
    if not pairs and not (len(left) >= 2 and len(right) >= 2 and
                          _union(left).intersects(fitz.Rect(0, _union(right).y0, w, _union(right).y1))):
        return [tuple(page_rect)]
    # Short lines should not pull the gutter into the neighbouring column.
    lo = max(l.x1 for l, _ in pairs) if pairs else max(r.x1 for r in left)
    hi = min(r.x0 for _, r in pairs) if pairs else min(r.x0 for r in right)
    split = min(max(.5*w, lo), hi) if lo < hi else .5*w
    if not .43*w <= split <= .57*w:
        split = .5*w
    for item in items:
        r = item.box
        owner = fitz.Rect(item.area.get("box", r))
        spans = r.x0 < split - .025*w and r.x1 > split + .025*w
        if owner.x0 < split-.05*w and owner.x1 > split+.05*w:
            # A broad model region can also enclose two independent columns.
            spans |= any(i.area is item.area and i.box.x0 < split-.05*w
                         and i.box.x1 > split+.05*w for i in items)
        item.col = -1 if spans or item.kind == "header_footer" else int(_cx(r) >= split)
    return [(0., 0., split, page_rect.height), (split, 0., w, page_rect.height)]


def _ordered(items):
    """Use spanning rows as separators between successive column bands."""
    def key(i):
        return (_cy(i.box), i.box.x0)
    band = []
    for item in sorted(items, key=key):
        if item.col == -1:
            yield from _sort_rows(band)
            band.clear()
            yield item
        else:
            band.append(item)
    yield from _sort_rows(band)


def _sort_rows(band):
    """OCR may split justified prose at an unusually wide space."""
    row = []
    for item in sorted(band, key=lambda i: i.col):
        if row and (item.col != row[0].col or not _same_row(row[0].box, item.box)):
            yield from sorted(row, key=lambda i: i.box.x0)
            row = []
        row.append(item)
    yield from sorted(row, key=lambda i: i.box.x0)


def _toc_level(prefix):
    if not prefix:
        return 0
    token = prefix[1]
    if token[0].isdigit():
        return 2 + token.count(".")
    return 0 if re.fullmatch("[IVXLCDM]+", token) else 1


def _toc(items):
    """Pair separate page numbers by baseline, then walk back over hanging lines."""
    removed = set()
    for item in items:
        if item.kind not in ("paragraph", "heading") or not _PAGE.fullmatch(item.text):
            continue
        choices = [i for i in items if i.kind in ("paragraph", "heading") and i.col == item.col
                   and i.box.x1 < item.box.x0 and _same_row(i.box, item.box) and not i.number]
        if not choices:
            continue
        target = max(choices, key=lambda i: i.box.x1)
        # Do not detach a count or year from running prose. A page strip
        # terminates the row and is either aligned or separated by a wide gap.
        if any(i.col == item.col and i.box.x0 >= item.box.x1 and _same_row(i.box, item.box)
               for i in items):
            continue
        aligned = any(i is not item and i.col == item.col and _PAGE.fullmatch(i.text)
                      and abs(i.box.x1-item.box.x1) < item.box.height for i in items)
        if not aligned and item.box.x0-target.box.x1 < 1.5*item.box.height:
            continue
        target.number = item.text
        target.auxiliary.extend(item.lines)
        target.box |= item.box
        removed.add(id(item))
    rows = [i for i in items if id(i) not in removed]
    candidates = []
    for idx, item in enumerate(rows):
        if item.kind not in ("paragraph", "heading"):
            continue
        prefix = _PREFIX.match(item.text)
        suffix = _TRAILING.search(item.text) if not item.number else None
        if item.number or (suffix and (prefix or re.search(r"[.·…]{2,}", suffix[0]))):
            candidates.append((idx, suffix))
    for idx, suffix in candidates:
        row = rows[idx]
        if suffix and not re.search(r"[.·…]{2,}", suffix[0]):
            if not any(j != idx and rows[j].col == row.col and
                       abs(rows[j].box.x1-row.box.x1) < 1.5*row.box.height for j, _ in candidates):
                continue
        if suffix:
            row.number = suffix[1]
            row.lines[0] = {**row.lines[0], "text": row.text[:suffix.start()].rstrip()}
        start = idx
        while start > 0 and not _PREFIX.match(rows[start].text):
            prev = rows[start-1]
            if (prev.kind != "paragraph" or prev.number or prev.col != row.col
                    or not _can_continue(prev, rows[start]) or prev.box.x0 > rows[start].box.x0+2):
                break
            start -= 1
        if not _PREFIX.match(rows[start].text):
            start = idx
        first = rows[start]
        first.kind, first.number = "toc_entry", row.number
        first.level = _toc_level(_PREFIX.match(first.text))
        for continued in rows[start+1:idx+1]:
            first.append(continued)
            removed.add(id(continued))
    result = [i for i in rows if id(i) not in removed]
    # C, D, I, V etc. are ambiguous. An alphabetic sibling at the same
    # indentation is stronger evidence than the Roman numeral alphabet.
    letters = [i for i in result if i.kind == "toc_entry" and i.level == 1]
    for i in result:
        if (i.kind == "toc_entry" and re.match(r"^[IVXLCDM][.)]\s", i.text)
                and any(a.col == i.col and abs(a.box.x0-i.box.x0) < 4 for a in letters)):
            i.level = 1
    return result


def _can_continue(a, b):
    if a.col != b.col or not a.lines or not b.lines:
        return False
    last, r = fitz.Rect(a.lines[-1]["box"]), b.box
    step = _cy(r) - _cy(last)
    h = max(last.height, r.height)
    if _same_row(last, r):
        return (a.area == b.area and a.kind == b.kind and a.kind in ("paragraph", "caption")
                and -.4*h <= r.x0-last.x1 <= 1.4*h)
    if a.kind == b.kind and a.kind in ("paragraph", "caption") and (
            (a.area and a.area is b.area)
            or _same_row(fitz.Rect(a.lines[0]["box"]), last)
            and len(a.lines) > 1):
        low = -0.15*h if (a.kind == "caption" and a.area and a.area is b.area) else h*.45
        return low < step <= 1.65*h and r.x0 < a.box.x1 and r.x1 > a.box.x0
    return (h*.45 < step <= 1.65*h and min(r.x1, last.x1) > max(r.x0, last.x0)
            and abs(r.x0-last.x0) <= max(2.3*h, .18*last.width))


def _paragraphs(items):
    groups = []
    for item in items:
        prev = groups[-1] if groups else None
        if (prev and item.kind in ("paragraph", "caption", "reference_block", "footnote")
                and _can_continue(prev, item)
                and not (item.kind == "caption" and _CAPTION.match(item.text) and not item.continues)):
            last = prev.lines[-1]
            terminal = _END.search(last["text"])
            indent = item.box.x0 - prev.box.x0
            new_para = terminal and not _same_row(fitz.Rect(last["box"]), item.box) and (
                indent > .55*item.box.height or
                (item.area and prev.area and item.area is not prev.area) or
                fitz.Rect(last["box"]).width < .76*item.box.width)
            wrap = (prev.kind == "caption" and item.kind == "paragraph" and
                    not (terminal and prev.area.get("label") in _CAP_LABELS))
            if (item.kind == prev.kind or wrap) and not new_para:
                prev.append(item)
                continue
        groups.append(item)
    return groups


# Limit bare Latin terms to explicit notation or a detector-confirmed variable.
# Match longest expressions first so that a denominator's script stays attached.
_MARKS = "○●□■△▲"
_SCRIPT = r"(?:[_^](?:\{[A-Za-z0-9+-]+\}|[A-Za-z0-9]+)|[₀-₉⁰¹²³⁴⁵⁶⁷⁸⁹]+)"
_VAR = rf"(?:[A-Za-zα-ωΑ-Ωµ]{_SCRIPT}*|TN)"
_RHS = rf"(?:{_VAR}(?:/√?\d+)?|[a-z]{{2}}|\d+(?:\.\d+)?(?:π[a-z]?|[a-z]\*?)?)"
_EXPR = re.compile(
    rf"[{_MARKS}]|√\d+|/?∂[a-zA-Zα-ω](?!\w)|"
    rf"(?<!\w)(?:"
    rf"(?:\d[spdf]{_SCRIPT}\s*)+\d[spdf]{_SCRIPT}|"
    rf"(?:⟨[α-ωµ]⟩|{_VAR})\s*[=≈≡≤≥]\s*{_RHS}|"
    rf"{_VAR}\s*/\s*(?:TN|{_VAR})|"
    rf"(?:{_VAR}|[A-Z]\d)\([A-Za-zα-ω0-9,]+\)|"
    rf"[A-Za-zα-ωΑ-Ωµ]{_SCRIPT}+|[α-ωΑ-Ωµ]|\d*TN|T"
    rf")(?!\w)|[≤≥±∓≈≡∑∫√×÷∂∇∞=]"
    # 后面没有编号的 § 不是章节号，而是 OCR 认错的字形（例如竖排小分数）。
    r"|(?<!§)§(?!§|\s*\d)"
)
# OCR 整个漏掉一个字形时，会留下孤立的逗号、句点或两个连续空格。
_OMITTED = re.compile(r"(?:^|(?<=\s))(?=,(?:\s|$))|(?<=\s)(?=\.(?:\s|$))|(?<=\S\s)(?=\s\S)")
# 括号里的图例标记被漏掉后，会剩下空括号或左括号后的空格。
_EMPTY_PAREN = re.compile(r"\((?=\s*\)|\s+\S)")
# 可能带下标的短词；是否真是下标只由墨迹的高低位置决定。
_SCRIPTED = re.compile(r"(?<!\S)(?:([A-Za-z][A-Za-z0-9]{1,4})(?=\s*=)"
                       r"|([µμα-ωΑ-Ω][A-Za-z0-9]{1,4}|[A-Za-z][A-Z0-9])(?=[.,;:)]*(?:\s|$)|\s*=))")
# 单独成词的大写字母，上方可能有被漏掉的波浪线或横线。
_LETTER = re.compile(r"(?<!\S)([A-Z])(?=[.,;:)]*(?:\s|$)|\s*=)")
_UNKNOWN_GLYPH = "\N{REPLACEMENT CHARACTER}"
# 可能被 OCR 拉平的指数：10 的幂、单位的负指数、右括号后的指数；是否真是指数只看墨迹是否抬高。
_EXPONENT = re.compile(
    r"(?<![\d.])10\s?(?P<power>[-−–]?\s?\d{1,2})(?!\d|\.\d)"
    r"|(?<=[A-Za-z])(?P<unit>[-−–]\d)(?![\da-z]|\.\d)"
    r"|(?<=[)\]|〉>])(?P<group>\d{1,2}(?:/\d)?)(?!\d|\.\d)")
# 负号留在基线、数字已是上标（10−⁶）：不看墨迹也能确定负号属于指数。
_SPLIT_MINUS = re.compile(r"(?<=[A-Za-z0-9])[-−–](?=[⁰¹²³⁴⁵⁶⁷⁸⁹])")
# 普通单词不检查上下标；其余的词是否带上下标只看墨迹。
_PROSE = re.compile(r"[A-Z]?[^\W\d_A-Zα-ωΑ-Ω]{2,}(?:[-–'’][A-Za-z]*)*|\W*\w?\W*|[\d.,–-]+")
_EDGE_MARKS = ".,;:()[]\"“”‘’'"
# 扫描论文正文里不会出现的图形符号（q̂ 读成 ♀）。
_PICTOGRAPH = re.compile(r"[\u2600-\u27bf]")
# 句中变量后面直接连着的英文虚词（S3/S1and）。
_FUSED = re.compile(r"(?<=[A-Z]\d)(?=\(?(?:and|or|is|are|in|of|for|to|at|with|the)\b)")
# 表注序号：行首一个小写字母，后面是大写开头的作者名。
_NOTE_LABEL = re.compile(r"[a-z](?=\s?[A-Z][a-z]+\b)")
_NOTE = re.compile(r"[A-Z][a-z]+\b[\w .,]*\(\d{4}\)\.")
# 两三个小写字母的变量（v_e、k_z、a_0、d_xz）；常见英文短词除外，其余由墨迹决定。
_SHORT_VARIABLE = re.compile(
    r"(?!(?:of|to|in|is|it|as|at|by|be|we|or|an|on|no|so|do|if|up|us|he|me|my|go|et|al|vs|am|co|ca|cf|de|la|le|en|ed|ly|"
    r"re|un|st|nd|rd|th|cm|mm|nm|kg|ms|ns|[bcdfglmnprst]y)$)[a-z]{2}|d[xyz]{2}")
# y 的下伸笔画像下标；He、To 等不列入，它们常是 H_c、T_0 的误读。
_SHORT_WORD = re.compile(r"By|My|Any|May|Why|They|Many|Only|Very")
_SUPERSCRIPT = str.maketrans("0123456789-−–", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁻⁻", " ")


def _word_spans(line):
    pos = 0
    for word in line.get("words") or ():
        token = word["text"].strip()
        idx = line["text"].find(token, pos)
        if idx >= 0 and token:
            pos = idx + len(token)
            yield idx, pos, fitz.Rect(word["box"])


def _tightened(page, line):
    """OCR 框明显高于文字时（带进了邻行）按基线收紧，否则按行高定的阈值全部失准。"""
    r = fitz.Rect(line["box"])
    clip = r & page.rect
    if clip.is_empty or r.width < 1.5*r.height:
        return line
    pix = page.get_pixmap(clip=clip, dpi=300, colorspace=fitz.csGRAY, alpha=False)
    if pix.width <= 0 or pix.height <= 0:
        return line
    gray = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
    mask = (gray < min(200, .8*np.percentile(gray, 90))).astype("uint8")
    h = r.height*_SCALE
    # 贴着上下边缘的墨迹来自邻行。
    boxes = [(int(y), int(y+ht)) for _, y, _, ht, area in cv2.connectedComponentsWithStats(mask, 8)[2][1:]
             if area >= 4 and .15*h < ht < .8*h and y > 0 and y+ht < pix.height]
    if len(boxes) < 4:
        return line
    base = max((y1 for _, y1 in boxes), key=lambda v: sum(abs(y1-v) <= 2 for _, y1 in boxes))
    row = [base-y for y, y1 in boxes if abs(y1-base) <= 2]
    wanted = max(row)/.58
    if len(row) < 3 or h < 1.2*wanted:
        return line
    middle = pix.y+base-.29*wanted
    return {**line, "box": (r.x0, (middle-wanted/2)/_SCALE, r.x1, (middle+wanted/2)/_SCALE)}


def _advances(text):
    # Estimate proportional type rather than assigning the same width to i and W.
    widths = [fitz.get_text_length(c, fontname="tiro", fontsize=1) if ord(c) < 256
              else .55 for c in text]
    return np.cumsum([0., *widths])


class _Ink:
    """Connected components in a padded line. Work in pixels until the final crop."""

    def __init__(self, page, line):
        self.rect = r = fitz.Rect(line["box"])
        self.text = line["text"]
        self.words = list(_word_spans(line))
        self._words = None
        self._scale = 0.
        self.mask = None
        self.adv = _advances(self.text)
        margin = .38*r.height
        side = .8*r.height if re.match(r"^[a-zA-Zα-ω]\s*=", self.text) else 1
        clip = (r + (-side, -margin, 1, margin)) & page.rect
        h = self.h = max(r.height, 1.0)*_SCALE
        if clip.is_empty:
            self.x, self.y = r.x0*_SCALE, r.y0*_SCALE
            self.parts, self.gaps = [], []
            self.base = (_cy(r)*_SCALE - self.y) + .29*h
            return
        pix = page.get_pixmap(clip=clip, dpi=300,
                              colorspace=fitz.csGRAY, alpha=False)
        self.x, self.y = pix.x, pix.y
        if pix.width <= 0 or pix.height <= 0:
            self.parts, self.gaps = [], []
            self.base = (_cy(r)*_SCALE - self.y) + .29*h
            return
        gray = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
        mask = (gray < min(200, .8*np.percentile(gray, 90))).astype("uint8")
        self.mask = mask
        stats = cv2.connectedComponentsWithStats(mask, 8)[2][1:]
        mid = _cy(r)*_SCALE - self.y
        # Filter on centres, not edges. This keeps scripts outside the OCR band
        # without picking up ascenders from the following line.
        self.parts = sorted((int(x), int(y), int(x+w), int(y+ht), int(area))
                            for x, y, w, ht, area in stats if area >= 4
                            and abs(y+ht/2-mid) <= .61*h and ht < 1.45*h and w < 3*h)
        bottoms = [y1 for _, y, _, y1, _ in self.parts if y1-y > .32*h and y < mid+1]
        self.base = median(bottoms) if bottoms else mid+.29*h
        self.gaps = []
        end = 0
        for x, _, x1, _, _ in self.parts:
            if x > end:
                self.gaps.append((end, x))
            end = max(end, x1)
        self.gaps.append((end, pix.width))

    def estimate(self, idx):
        return (self.rect.x0 + self.rect.width*self.adv[idx]/self.adv[-1])*_SCALE-self.x

    def _edge(self, idx, left, target=None):
        if target is None:
            target = self.estimate(idx)
        # At word boundaries prefer an actual word space over a glyph side bearing.
        space = (idx > 0 and self.text[idx-1].isspace() if left
                 else idx < len(self.text) and self.text[idx].isspace())
        def cost(pair):
            a, b = pair
            return abs((b if left else a)-target) - min(b-a, .35*self.h)*(1.3 if space else .25)
        if self.gaps:
            a, b = min(self.gaps, key=cost)
            if cost((a, b)) < .45*self.h:
                return (a+b)/2
        return target

    def _span(self, start, stop):
        """先锁定所在单词的墨迹范围，再在单词内部找边界；对不齐时沿用整行估算。"""
        word = next((w for w in self._aligned() if w[0] <= start and stop <= w[1] and w[2]), None)
        if word is None:
            return self._edge(start, True), self._edge(stop, False)
        a, b, parts = word
        x0, x1 = min(p[0] for p in parts), max(p[2] for p in parts)
        scale = (x1-x0)/max(self.adv[b]-self.adv[a], .01)

        def edge(idx, left):
            return self._edge(idx, left, x0+(self.adv[idx]-self.adv[a])*scale)
        return x0-1 if start == a else edge(start, True), x1+1 if stop == b else edge(stop, False)

    def locate(self, start, stop, detector_box=None):
        matched = [(a, b, r) for a, b, r in self.words if b > start and a < stop]
        if matched and matched[0][0] <= start and matched[-1][1] >= stop:
            a, b, first = matched[0]
            lo = first.x0 + first.width*(self.adv[start]-self.adv[a])/(self.adv[b]-self.adv[a])
            a, b, last = matched[-1]
            hi = last.x1 - last.width*(self.adv[b]-self.adv[stop])/(self.adv[b]-self.adv[a])
            left, right = lo*_SCALE-self.x, hi*_SCALE-self.x
            origin = "words"
        elif detector_box is not None:
            left, right = detector_box.x0*_SCALE-self.x, detector_box.x1*_SCALE-self.x
            origin = "mfd"
        else:
            left, right = self._span(start, stop)
            origin = "ink"
        # Two horizontal strokes give a much stronger anchor than estimated
        # advances, especially when OCR omitted a subscript just before '='.
        raw = self.text[start:stop]
        if raw in ("×", "±") and origin == "ink":
            # 邻近的数字与运算符宽度相近，必须看形状；认不出就保留 OCR 文字。
            shaped = [ps for ps in (self._cross(p) if raw == "×" else self._plus_minus(p) for p in self.parts) if ps]
            middle = (left+right)/2
            found = min(shaped, key=lambda ps: abs((ps[0][0]+ps[0][2])/2-middle), default=None)
            if found is None or abs((found[0][0]+found[0][2])/2-middle) > 1.1*self.h:
                return None
            return self.bounds(found), origin
        if "=" in raw or raw == "≡" or self.text[stop:].lstrip().startswith("="):
            anchor = self.estimate(start + raw.index("=") if "=" in raw else stop)
            bars = [p for p in self.parts if p[2]-p[0] > .32*self.h
                    and p[3]-p[1] < .15*self.h and abs(p[0]-anchor) < 1.2*self.h]
            pairs = [(p, q) for p in bars for q in bars if 0 < q[1]-p[1] < .3*self.h
                     and abs(p[0]-q[0])+abs(p[2]-q[2]) < .18*self.h]
            if pairs:
                pair = min(pairs, key=lambda pq: abs(pq[0][0]-anchor))
                bar_x = min(p[0] for p in pair)
                if raw in ("=", "≡"):
                    return self.bounds([p for p in bars if abs(p[0]-bar_x) < .1*self.h]), origin
                if "=" not in raw:
                    right = bar_x
                elif origin == "ink" and len(raw.split("=")[0].strip()) == 1:
                    before = [p for p in self.parts if bar_x-.45*self.h < p[2] <= bar_x
                              and p[3]-p[1] > .28*self.h]
                    if before:
                        left = max(before, key=lambda p: p[2])[0]
        parts = [p for p in self.parts if left <= (p[0]+p[2])/2 < right]
        body = [p for p in parts if self._on_line(p)]
        if body:
            parts = [p for p in parts if p in body or self._accent(p, body)]
        if start and self.text[start-1] in "')]”" and len(parts) > 1 and parts[0][2]-parts[0][0] < .2*self.h:
            parts.pop(0)
        if self.text[stop:stop+1] in (".", ",", ";", ":"):
            while len(parts) > 1 and parts[-1][2]-parts[-1][0] < .2*self.h and (
                    parts[-1][3]-parts[-1][1] < .29*self.h and parts[-1][1] > self.base-.25*self.h):
                parts.pop()
        if origin == "ink" and parts:
            if raw[-1].isdigit() and re.match(r"\.\d", self.text[stop:]):
                return None  # 数字还没结束，截断后会变成另一个数。
            parts = self._complete(raw, self._brackets(raw, parts))
            if parts and self._scale and len(raw) > 1 and not self._plausible(start, stop, parts):
                return None
        if not parts:
            return None
        # A small, lowered component can be missing from both OCR text and word box.
        end = max(p[2] for p in parts)
        if raw[-1].isalpha():
            for p in self.parts:
                if (end-2 <= p[0] <= end+.12*self.h and p[3] > self.base+.08*self.h
                        and p[3]-p[1] >= .29*self.h and p[2]-p[0] >= .18*self.h):
                    parts.append(p)
        return self.bounds(parts), origin

    def _cross(self, part):
        """×：四角有墨，四边中点没有。"""
        x, y, x1, y1, _ = part
        w, h = x1-x, y1-y
        if not (.8 < w/h < 1.25 and .28*self.h < w < .85*self.h):
            return None
        g = self.mask[y:y1, x:x1]
        a, b = max(1, round(h*.3)), max(1, round(w*.3))
        corners = all(c.any() for c in (g[:a, :b], g[:a, -b:], g[-a:, :b], g[-a:, -b:]))
        a, b = max(1, round(h*.2)), max(1, round(w*.2))
        m, n = h//2, w//2
        edges = any(e.any() for e in (g[:a, n-b//2:n+b//2+1], g[-a:, n-b//2:n+b//2+1],
                                      g[m-a//2:m+a//2+1, :b], g[m-a//2:m+a//2+1, -b:]))
        return [part] if corners and not edges else None

    def _plus_minus(self, part):
        """±：上方是十字，正下方有一条等宽短横；两者可能相连。"""
        x, y, x1, y1, _ = part
        w, h = x1-x, y1-y
        if not .3*self.h < w < .85*self.h or not .3*self.h < h < 1.1*self.h:
            return None
        g = self.mask[y:y1, x:x1]
        wide = [i for i, row in enumerate(g) if row.mean() > .85]
        thin = max(3, round(.14*self.h))
        groups = [i for k, i in enumerate(wide) if k == 0 or i-wide[k-1] > 1]
        corner = g[:max(1, h//5), :max(1, w//4)].any() or g[:max(1, h//5), -max(1, w//4):].any()
        if corner or not wide or len(wide) > 2*thin:
            return None
        if len(groups) == 2 and groups[1] > .7*h:
            return [part]
        bars = [q for q in self.parts if q[3]-q[1] <= thin and abs(q[0]-x)+abs(q[2]-x1) < .25*self.h
                and -.05*self.h <= q[1]-y1 < .25*self.h]
        return [part, bars[0]] if len(groups) == 1 and bars else None

    def _brackets(self, raw, parts):
        """公式两端的括号按原文取舍：不带进多余的，也不丢掉应有的。"""
        def narrow(p):
            return p[2]-p[0] < .24*self.h and p[3]-p[1] > .5*self.h
        parts = sorted(parts)
        if raw[0] not in "([⟨|/√∂1lIi" and len(parts) > 1 and narrow(parts[0]):
            parts = parts[1:]
        if raw[-1] in ")⟩" and not narrow(parts[-1]):
            close = [p for p in self.parts if narrow(p) and -2 <= p[0]-parts[-1][2] < .15*self.h]
            parts += close[:1]
        return parts

    def _main(self, part):
        """正文大小、落在基线上的字符；上下标、标点和运算符都不算。"""
        return (part[3]-part[1] > .27*self.h and part[1] < self.base-.31*self.h
                and part[3] > self.base-.12*self.h)

    def _complete(self, raw, parts):
        """首字母和数字位数必须与文字一致；补不齐就返回空表，保留 OCR 文字。"""
        parts = sorted(parts)
        rest = sorted(p for p in self.parts if self._on_line(p) and p not in parts)
        if raw[0].isalpha() or raw[0] == "∂":
            while parts and not self._main(parts[0]):
                before = [p for p in rest if p[0] < parts[0][0] and parts[0][0]-p[2] < .12*self.h]
                if not before:
                    return []
                parts.insert(0, before[-1])
                rest.remove(before[-1])
        if len(raw) == 1 and (raw.isalpha() or raw == "∂"):
            return parts if sum(map(self._main, parts)) == 1 else []
        if raw[0].isalpha() and raw[1:2] == "(":
            opening = next((i for i, p in enumerate(parts) if i and p[2]-p[0] < .24*self.h
                            and p[3]-p[1] > .5*self.h), None)
            if opening is None:
                return []
            heads = [i for i in range(opening) if self._main(parts[i])]
            # 上下标粘连成一块（C_i^μ），比任何大写字母都高：首字母是紧挨在前面的那个。
            while re.match(r"[A-PR-Z]", raw) and len(heads) > 1 and heads[-1]-heads[-2] == 1 and (
                    parts[heads[-1]][1] < self.base-.5*self.h and parts[heads[-1]][3] > self.base+.09*self.h
                    and parts[heads[-1]][0]-parts[heads[-2]][2] < .12*self.h):
                heads.pop()
            return parts[heads[-1]:] if heads else []
        number = re.search(r"[=≈≡≤≥]\s*(\d+(?:\.\d+)?)$", raw)
        if number:
            bars = [p for p in parts if p[2]-p[0] > .32*self.h and p[3] < self.base+.06*self.h
                    and not self._main(p)]
            if not bars:
                return []
            edge = max(p[2] for p in bars)
            # 数字粘连时块数会变少，不能拿后面的乘号凑数。
            digits = [p for p in parts if p[0] >= edge-1 and self._main(p) and not self._cross(p)]
            wanted = sum(c.isdigit() for c in number[1])
            for p in rest:
                if (len(digits) < wanted and digits and not self._cross(p) and p[0] >= digits[-1][2]-1
                        and p[0]-parts[-1][2] < .2*self.h):
                    parts.append(p)
                    digits += [p] if self._main(p) else []
            if len(digits) != wanted:
                return []
            # 等式里没有上标：悬在上方的墨迹来自上一行。
            parts = [p for p in parts if p[0] < digits[-1][2]
                     and (p[3] > self.base-.42*self.h or self._accent(p, digits+parts[:1]))]
        return parts

    def _plausible(self, start, stop, parts):
        """裁片宽度应与文字相符；明显缺字或多字时宁可保留 OCR 文字。"""
        expected = (self.adv[stop]-self.adv[start])*self._scale
        parts = sorted(parts)
        # OCR 常漏掉末尾的下标（T/T_N 读成 T/T），下标本身不算多裁。
        while len(parts) > 1 and self.text[stop-1].isalpha() and parts[-1][1] > self.base-.31*self.h:
            parts.pop()
        width = max(p[2] for p in parts)-min(p[0] for p in parts)
        return -.13*self.h-.17*expected <= width-expected <= .2*self.h+.2*expected

    def bounds(self, parts):
        # 整块落在行外的墨迹属于上下邻行，不能撑大裁片。
        parts = [p for p in parts if p[1] < self.base+.22*self.h and p[3] > self.base-.75*self.h] or parts
        # 行略有倾斜时固定距离不够准：与本行主体之间隔着空白的碎块也来自邻行，变音符号除外。
        core = [p for p in parts if p[1] < self.base-.02*self.h and p[3] > self.base-.35*self.h]
        if core:
            top, bottom = min(p[1] for p in core), max(p[3] for p in core)
            kept = [p for p in parts if p in core or p[1] < bottom+.05*self.h and (
                p[3] > min(top, self.base-.55*self.h)
                or p[2]-p[0] >= .8*(p[3]-p[1]) and self._accent(p, core))]

            def stacked(p):
                """= ≃ ≤ 的横笔上下叠放、宽度相近。"""
                w = p[2]-p[0]
                return w > .15*self.h and p[3]-p[1] < .5*w and any(
                    abs(p[0]-q[0])+abs(p[2]-q[2]) < .3*w and max(p[1]-q[3], q[1]-p[3]) < .25*self.h for q in kept)
            parts = [p for p in parts if p in kept or stacked(p)]
        return fitz.Rect((self.x+min(p[0] for p in parts))/_SCALE,
                         (self.y+min(p[1] for p in parts))/_SCALE,
                         (self.x+max(p[2] for p in parts))/_SCALE,
                         (self.y+max(p[3] for p in parts))/_SCALE)

    def _on_line(self, part):
        """上一行的下伸笔画和下标整体位于本行大写字母顶部以上。"""
        return part[1] > 1 and part[3] > self.base-.55*self.h

    def _accent(self, part, body):
        """变音符号（Å、Q̃）紧贴在正下方的字母上，上一行的残墨则不会。"""
        return part[1] > 0 and part[3]-part[1] < .3*self.h and any(
            q[0]-.1*self.h <= (part[0]+part[2])/2 <= q[2]+.1*self.h
            and -.1*self.h <= q[1]-part[3] <= .14*self.h for q in body)

    def _aligned(self):
        """按宽度把 OCR 单词与墨迹块一一对位；对不齐时返回空表，不猜测。

        空字符串代表两个连续空格之间漏掉的字形，单独的 "," 或 "." 代表标点前漏掉的字形。
        """
        if self._words is not None:
            return self._words
        self._words = []
        tokens = [(m.start(), m.end()) for m in re.finditer(r"\S+|(?<=\S\s)(?=\s\S)", self.text)]
        body = [p for p in self.parts if self._on_line(p)]
        segments = []
        for p in body:
            if segments and p[0]-segments[-1][1] <= .08*self.h:
                segments[-1][1] = max(segments[-1][1], p[2])
                segments[-1][2].append(p)
            else:
                segments.append([p[0], p[2], [p]])
        # 过长的行、连续丢失多个字形的行都不可靠。
        if not segments or not tokens or len(tokens) > 40 or len(segments) > 110 or re.search(r"\s{3,}", self.text):
            return self._words
        if len(tokens) < 3:
            # 一两个词的短行无法统计比例，只在词间空白的个数正好相符时对位。
            gaps = [q[0]-p[1] for p, q in zip(segments, segments[1:])]
            breaks = [i for i, gap in enumerate(gaps, 1) if gap > .3*self.h]
            if len(tokens) == 2 and not breaks and gaps and max(gaps) > .22*self.h and (
                    sum(gap > .6*max(gaps) for gap in gaps) == 1):
                breaks = [gaps.index(max(gaps))+1]  # 排得紧的行，唯一明显的空隙就是词距
            if len(tokens) == 1 and len(self.text) > 3:
                breaks = []  # 单个式子内部的空隙不是词间空白
            if len(breaks) == len(tokens)-1:
                edges = [0, *breaks, len(segments)]
                self._words = [(a, b, [p for _, _, ps in segments[i:j] for p in ps])
                               for (a, b), i, j in zip(tokens, edges, edges[1:])]
            return self._words
        solid = [self.adv[b]-self.adv[a] for a, b in tokens]
        ink = sum(b-a for a, b, _ in segments)
        scale = ink/max(sum(solid), .1)
        for _ in range(3):
            best = self._match(tokens, solid, segments, scale)
            if best is None:
                return self._words
            pairs = [(solid[i], segments[b-1][1]-segments[a][0]) for i, (a, b) in enumerate(best)
                     if tokens[i][1]-tokens[i][0] > 2]
            if len(pairs) < 2:
                return self._words
            scale = median(w/e for e, w in pairs)
        errors = [abs(w-e*scale)/max(self.h, e*scale) for e, w in pairs]
        if median(errors) > .15 or sum(e > .4 for e in errors) > .2*len(errors):
            return self._words
        self._scale = scale
        for (start, stop), (a, b) in zip(tokens, best):
            self._words.append((start, stop, [p for _, _, ps in segments[a:b] for p in ps]))
        return self._words

    def _match(self, tokens, solid, segments, scale):
        costs = {0: (0., ())}
        gaps = [(b[0]-a[1])/self.h for a, b in zip(segments, segments[1:])]
        for i, (start, stop) in enumerate(tokens):
            raw = self.text[start:stop]
            following = {}
            for a, (cost, path) in costs.items():
                inner = 0.
                for b in range(a+1, min(len(segments), a+max(14, stop-start+4))+1):
                    if b > a+1:
                        inner += max(0., gaps[b-2]-.17)
                    width = (segments[b-1][1]-segments[a][0])/self.h
                    if raw in ("", ",", "."):
                        step = .1 if width < 1.3 else 5*width
                        # 标点必须归给漏掉的字形，不能并进后一个单词。
                        if raw and not self._stop(raw, segments[b-1][2][-1]):
                            step += .4
                    else:
                        step = abs(width-solid[i]*scale/self.h)
                    # 同一个单词内部不应跨过明显的词间空白，两个单词之间则应当有空白。
                    step += inner
                    if b < len(segments):
                        step += max(0., .2-gaps[b-1])
                    if b not in following or cost+step < following[b][0]:
                        following[b] = cost+step, (*path, (a, b))
            # 只保留代价最低的若干条路径，长行也能很快算完。
            costs = dict(sorted(following.items(), key=lambda item: item[1][0])[:16])
        result = costs.get(len(segments))
        return result and result[1]

    def _with_accents(self, parts):
        return parts + [p for p in self.parts if p not in parts and self._accent(p, parts)]

    def _comma(self, part):
        return (part[2]-part[0] < .25*self.h and .1*self.h < part[3]-part[1] < .4*self.h
                and self.base < part[3] < self.base+.3*self.h and part[1] > self.base-.25*self.h)

    def _stop(self, raw, part):
        """单独的逗号或句点。"""
        if raw == ",":
            return self._comma(part)
        w, h = part[2]-part[0], part[3]-part[1]
        return max(w, h) < .25*self.h and abs(part[3]-self.base) < .12*self.h

    def _parenthesized(self):
        """括号里漏掉的图例标记；只认有把握的圆和方，不猜其他字形。"""
        words = self._aligned()
        for m in _EMPTY_PAREN.finditer(self.text):
            i = next((i for i, (a, b, _) in enumerate(words) if a <= m.start() < b), None)
            if i is None:
                continue
            near = words[i:i+1 if self.text[m.end()] == ")" else i+2]
            parts = sorted(p for _, _, ps in near for p in ps)
            parts = [p for p in parts if not self._accent(p, [q for q in parts if q is not p])]
            tall = [p[2]-p[0] < .3*self.h and p[3]-p[1] > .5*self.h for p in parts]
            for opening, glyph, k in zip(parts, parts[1:], range(len(parts))):
                if not tall[k] or not .3*self.h < glyph[3]-glyph[1] < .9*self.h:
                    continue
                after = parts[k+2] if k+2 < len(parts) else None
                alone = after is None or tall[k+2] or after[0]-glyph[2] > .15*self.h
                marker = self._marker(glyph)
                full = self._with_accents([glyph])
                if alone and len(full) > 1 and self.text[m.end():].lstrip()[:1] in tuple("∧×·"):
                    yield m.end(), _UNKNOWN_GLYPH, self.bounds(full)
                if alone and marker != _UNKNOWN_GLYPH:
                    yield m.end(), marker, self.bounds([glyph])
                break

    def omitted(self):
        """返回 OCR 漏掉、但原图上确实存在的字形：(文字位置, 标记, 原图范围)。"""
        if _EMPTY_PAREN.search(self.text):
            yield from self._parenthesized()
        if not _OMITTED.search(self.text):
            return
        for start, stop, parts in self._aligned():
            if self.text[start:stop] not in ("", ",", "."):
                continue
            if stop > start:
                commas = [p for p in parts if self._stop(self.text[start:stop], p)]
                if not commas:
                    continue
                comma = max(commas, key=lambda p: p[0])
                parts = [p for p in parts if p is not comma and p[0] < comma[0]]
                # 紧贴在前面的分号、句点属于上一个单词。
                large = [p for p in parts if p[3]-p[1] > .3*self.h]
                if large:
                    parts = [p for p in parts if p[2] > min(q[0] for q in large)]
            if not parts:
                continue
            width = max(p[2] for p in parts)-min(p[0] for p in parts)
            height = max(p[3] for p in parts)-min(p[1] for p in parts)
            if not (.2*self.h < width < 1.3*self.h and .25*self.h < height < 1.3*self.h):
                continue
            marker = self._marker(parts[0]) if len(parts) == 1 else _UNKNOWN_GLYPH
            yield start, marker, self.bounds(self._with_accents(parts))

    def accented(self):
        """返回丢了上方记号的单个字母（Q̃ 读成 Q），两者在正文里含义不同。"""
        found = list(_LETTER.finditer(self.text))
        if not found:
            return
        words = {start: parts for start, _, parts in self._aligned()}
        for m in found:
            parts = words.get(m.start())
            if not parts:
                continue
            letter = parts[:1]
            if letter[0][3]-letter[0][1] < .35*self.h:
                continue
            full = self._with_accents(letter)
            if any(p[2]-p[0] > .2*self.h for p in full[1:]):
                yield *m.span(1), m[1], self.bounds(full)

    def _marker(self, part):
        """只命名有把握的圆和方；其余形状保留原图裁片，标记为未知。"""
        x, y, x1, y1, area = part
        w, h = x1-x, y1-y
        if not .85 < w/h < 1.18:
            return _UNKNOWN_GLYPH
        glyph, fill = self.mask[y:y1, x:x1], area/(w*h)

        def corners(share):
            a, b = max(1, round(h*share)), max(1, round(w*share))
            return sum(bool(c.any()) for c in (glyph[:a, :b], glyph[:a, -b:], glyph[-a:, :b], glyph[-a:, -b:]))

        if corners(.1) >= 3:
            shapes = "□■"
        elif corners(.1) == 0 and corners(.22) == 4:
            shapes = "○●"
        else:
            return _UNKNOWN_GLYPH
        inner = glyph[round(h*.3):round(h*.7), round(w*.3):round(w*.7)].mean()
        return shapes[0] if fill < .5 and inner < .05 else shapes[1] if inner > .95 else _UNKNOWN_GLYPH

    def scripted(self):
        """返回被 OCR 拉平成普通单词的带下标变量（S_calc 读成 Scale）。"""
        found = [m for m in _SCRIPTED.finditer(self.text)]
        if not found:
            return
        words = {start: parts for start, _, parts in self._aligned()}
        for m in found:
            parts = words.get(m.start())
            if not parts:
                continue
            equals = [p for p in parts if p[2]-p[0] > .32*self.h and p[3]-p[1] < .15*self.h]
            if equals:
                parts = [p for p in parts if p[2] <= min(q[0] for q in equals)+1]
            parts = [p for p in parts if p[3]-p[1] > .18*self.h]
            # 小号下标字母与逗号大小相近，只有文字里确有标点时才去掉末尾笔画。
            if self.text[m.end():m.end()+1] in (",", ";") and parts and self._comma(parts[-1]):
                parts.pop()
            if len(parts) < 2:
                continue
            first, *rest = parts
            if (first[3]-first[1] > .3*self.h and abs(first[3]-self.base) < .3*self.h
                    and all(p[3] > self.base+.09*self.h and p[1] > self.base-.31*self.h
                            and p[3]-p[1] < .85*(first[3]-first[1]) for p in rest)):
                yield *m.span(), m[0], self.bounds(self._with_accents(parts))

    def exponents(self):
        """返回原图上确实抬高的指数：(起, 止, 原文字, 墨迹)；个数或位数对不上就不改。"""
        found = list(_EXPONENT.finditer(self.text))
        if not found:
            return
        for start, stop, parts in self._aligned() or [(0, len(self.text), self.parts)]:
            wanted = [m for m in found if start <= m.start(m.lastgroup) < stop]
            if not wanted:
                continue
            raised, last, tall = [], None, 0
            parts = sorted(p for p in parts if self._on_line(p))
            for i, p in enumerate(parts):
                height = p[3]-p[1]
                if height <= .24*self.h:
                    continue  # 负号、标点和字母上的点
                tall += 1
                if p[3] >= self.base-.1*self.h or height >= .52*self.h or p[2]-p[0] > .6*self.h:
                    last = None
                    continue
                if last is None:
                    before = next((q for q in reversed(parts[:i])  # 跳过扫描噪点
                                   if max(q[2]-q[0], q[3]-q[1]) > .06*self.h), None)
                    bracket = before is not None and before[3]-before[1] > .45*self.h and (
                        before[2]-before[0] < .3*self.h)
                    raised.append((bracket, []))
                raised[-1][1].append(p)
                last = p
            # 单词较短时，指数可以占去一半以上的字形；整行未对位时仍从严。
            if sum(len(ps) for _, ps in raised) > (.65 if self._aligned() else .5)*tall:
                continue  # 基线估计不可靠
            # OCR 已经读对的上标也占一段墨迹，参与计数但不用改。
            known = [m for m in re.finditer(r"[⁰¹²³⁴-⁹]+", self.text) if start <= m.start() < stop]
            for grouped in (True, False):
                targets = [(m.start(m.lastgroup), m.end(m.lastgroup), m[m.lastgroup]) for m in wanted
                           if (m.lastgroup == "group") == grouped]
                if not targets:
                    continue
                targets += [(m.start(), m.end(), "") for m in known
                            if (self.text[m.start()-1:m.start()] in tuple(")]|〉>")) == grouped]
                targets.sort()
                runs = [ps for bracket, ps in raised if bracket == grouped]
                sizes = [len(re.sub(r"[^\d/]", "", raw)) or b-a for a, b, raw in targets]
                # OCR 会漏掉分数指数里的斜线（1/2 读成 12），此时墨迹恰好多一个。
                if len(runs) == len(sizes) and all(
                        len(ps) == size or grouped and size == 2 and raw.isdigit() and self._slashed(ps)
                        for size, (_, _, raw), ps in zip(sizes, targets, runs)):
                    yield from ((a, b, raw if len(ps) == size else f"{raw[0]}/{raw[1]}", ps)
                                for size, (a, b, raw), ps in zip(sizes, targets, runs) if raw)

    def _slashed(self, parts):
        """三个字形中间是一条从左下到右上的斜线。"""
        if len(parts) != 3:
            return False
        x, y, x1, y1, _ = parts[1]
        g = self.mask[y:y1, x:x1]
        a, b = max(1, (y1-y)//3), max(1, (x1-x)//3)
        return bool(g[:a, -b:].any() and g[-a:, :b].any()) and not (g[:a, :b].any() or g[-a:, -b:].any())

    def _holes(self, part):
        x, y, x1, y1, _ = part
        outside = np.pad(1-self.mask[y:y1, x:x1], 1, constant_values=1).astype("uint8")
        areas = cv2.connectedComponentsWithStats(outside, 4)[2][1:, 4]
        return sum(int(a) >= 6 for a in areas)-1  # 减去字形外面的那一块

    def deltas(self):
        """δ 常被读成 8：8 有两个孔，δ 只有一个。字符与墨迹数对不上就不改。"""
        # 一两个词的短行多是坐标刻度，手写体的 8 常不闭合，不作判断。
        for start, stop, parts in self._aligned() if "8" in self.text and len(self.text.split()) > 2 else ():
            word = self.text[start:stop]
            if "8" not in word:
                continue
            chars = [i for i, c in enumerate(word) if c.isalnum() or c in "()[]±∂/"]
            glyphs = sorted(p for p in parts if p[3]-p[1] > .35*self.h)
            if len(chars) != len(glyphs):
                continue
            for i, part in zip(chars, glyphs):
                if word[i] == "8" and self._holes(part) == 1:
                    yield start+i, start+i+1, "δ", self.bounds([part])

    def _perpendicular(self, part):
        """⊥：底部一条贯通横线，正中一根竖线，两侧上方没有墨。"""
        x, y, x1, y1, _ = part
        w, h = x1-x, y1-y
        if not (.22*self.h < w < .85*self.h and .22*self.h < h < .8*self.h):
            return False
        g, thin = self.mask[y:y1, x:x1], max(2, round(.14*self.h))
        stem = g[:max(1, h-thin-1)]
        columns = np.flatnonzero(stem.any(0))
        return bool((g[-thin:].mean(1) > .85).any() and len(columns) and columns[-1]-columns[0]+1 < .3*w
                    and abs((columns[0]+columns[-1])/2-w/2) < .15*w
                    and stem[:, columns[0]:columns[-1]+1].mean() > .65)

    def _relations(self):
        """⊥ 与 ∥ 常被读成 1、l、I，或整个漏掉。"""
        found = [[p] for p in self.parts if self._perpendicular(p)]
        # ∥ 是两根紧挨着、等高且没有衬线的细竖线。
        bars = [p for p in self.parts if p[2]-p[0] < .12*self.h and p[3]-p[1] > .45*self.h
                and p[3] > self.base+.06*self.h and p[4] > .5*(p[2]-p[0])*(p[3]-p[1])]
        return found+[[p, q] for p, q in zip(bars, bars[1:]) if -1 <= q[0]-p[2] < .22*self.h
                      and abs(p[1]-q[1]) < .06*self.h and abs(p[3]-q[3]) < .06*self.h]

    def _around(self, glyphs):
        """从给定墨迹向两侧扩展到词间空白为止。"""
        chosen, rest = list(glyphs), [p for p in self.parts if self._on_line(p) and p not in glyphs]
        grown = True
        while grown:
            left, right = min(p[0] for p in chosen), max(p[2] for p in chosen)
            grown = [p for p in rest if p[0] <= right+.2*self.h and p[2] >= left-.2*self.h]
            chosen += grown
            rest = [p for p in rest if p not in grown]
        return sorted(chosen)

    def compounds(self):
        """竖排小分数和 ⊥、∥ 会被 OCR 漏掉或读成别的字；按形状来认，整词裁原图。"""
        def digit(p, bar):
            return (bar[0]-.12*self.h <= (p[0]+p[2])/2 <= bar[2]+.12*self.h
                    and p[2]-p[0] < .45*self.h and .2*self.h < p[3]-p[1] < .5*self.h)
        found = []
        for bar in self.parts:
            if not (.14*self.h < bar[2]-bar[0] < .75*self.h and bar[3]-bar[1] < .12*self.h):
                continue
            above = [p for p in self.parts if digit(p, bar) and 0 <= bar[1]-p[3] < .2*self.h]
            below = [p for p in self.parts if digit(p, bar) and 0 <= p[1]-bar[3] < .2*self.h]
            if above and below:
                found.append((bar, [bar, *above, *below]))
        relations = self._relations()
        if len(re.findall(r"⊥|∥|\|\|", self.text)) < len(relations):
            found += [(glyphs[0], glyphs) for glyphs in relations]
        words = self._aligned() if found else []
        for bar, glyphs in found:
            i = next((i for i, (_, _, ps) in enumerate(words) if bar in ps), None)
            if i is None:
                continue
            start, stop, parts = words[i]
            word = self.text[start:stop]
            if len(word) > 2 and word.isalpha() and i+1 < len(words):
                # 分数单独成块、被归到前一个普通单词时，它属于后面的式子。
                start, stop, parts = words[i+1]
                parts = parts+glyphs
            parts = sorted(set(parts))
            if any(q[0]-max(p[2] for p in parts[:k+1]) > .25*self.h for k, q in enumerate(parts[1:])):
                # 单词内部出现词间空白，说明与邻词错位：以符号为中心按空白重新划界。
                parts = self._around(glyphs)
                owners = [w for w in words if set(w[2]) & set(parts) and not re.fullmatch(r"[a-z]{2,}", self.text[w[0]:w[1]])]
                if len(owners) != 1:
                    continue
                start, stop, _ = owners[0]
            body, parts = self._unpunctuated(start, stop, parts)
            yield start, start+len(body), body or _UNKNOWN_GLYPH, self.bounds(self._with_accents(parts)), self.bounds(glyphs)

    def _unpunctuated(self, start, stop, parts):
        """去掉单词末尾的标点及其墨迹。"""
        body = self.text[start:stop].rstrip(".,;:")
        if parts and self.text[start:stop] == body+",":
            # 逗号高约 .24 行高；明显更高的是被读成逗号的下标（S₁ 读成 “S,”）。
            last = max(parts, key=lambda p: p[0])
            if last[3]-last[1] > .33*self.h and last[1] > self.base-.31*self.h and last[3] > self.base+.09*self.h:
                return body+",", parts
        if len(body) < stop-start and len(parts) > 1:
            last = max(parts, key=lambda p: p[0])
            if last[2]-last[0] < .25*self.h and last[3]-last[1] < .4*self.h:
                # 分号、冒号由上下两块组成，一起去掉。
                parts = [p for p in parts if p[0] < last[0]-.1*self.h or p[3]-p[1] >= .4*self.h]
        return body, parts

    def _stacked(self, parts):
        """同一个字母右侧上下叠排的上标和下标（S₁³）。"""
        small = [p for p in parts if .24*self.h < p[3]-p[1] < .5*self.h and p[2]-p[0] < .4*self.h]
        return any(p[3] < self.base-.2*self.h and q[1] > self.base-.31*self.h and q[3] > self.base+.09*self.h
                   and min(p[2], q[2]) > max(p[0], q[0]) for p in small for q in small)

    def _dropped(self, parts):
        """整个词都落在下标位置，说明它是前一个字母的下标（γ_TN⁻）。"""
        return bool(parts) and (all(p[1] > self.base-.27*self.h for p in parts)
                                and sum(p[3]-p[1] > .24*self.h and p[3] > self.base+.12*self.h for p in parts) >= 1
                                and not any(self._comma(p) and p[2]-p[0] < .18*self.h for p in parts))

    def _primes(self, parts):
        """紧跟首字母、悬在上方的撇号个数。"""
        return sum(p[3] < self.base-.3*self.h and p[2]-p[0] < .22*self.h and .1*self.h < p[3]-p[1] < .35*self.h
                   for p in parts[1:4])

    def _sides(self, start, stop, parts):
        """很长的等式按等号分段，各段单独判断，免得把数值也裁成图。"""
        word = self.text[start:stop]
        compound = re.match(r"[a-z]{3,}-(?=[A-Z][a-z]?\W*$)", word)
        if re.match(r"[∆Δ]\d-[a-z]{3}", word):
            # ∆5-symmetry：只看连字符前的变量。
            dash = next((p for p in sorted(parts) if p[3]-p[1] < .18*self.h and p[1] > self.base-.35*self.h
                         and p[3] < self.base-.08*self.h), None)
            before = [p for p in parts if dash and p[2] <= dash[0]+1]
            return [(start, start+2, before)] if before else [(start, stop, parts)]
        if compound:
            # single-Qz：连字符前是要翻译的单词，只看后面的变量。
            dash = [p for p in parts if p[3]-p[1] < .15*self.h and .15*self.h < p[2]-p[0] < .5*self.h
                    and p[1] > self.base-.35*self.h and p[3] < self.base-.08*self.h]
            after = [p for p in parts if dash and p[0] >= dash[-1][2]-1]
            return [(start+compound.end(), stop, after)] if len(dash) == 1 and after else [(start, stop, parts)]
        bars = [p for p in parts if p[2]-p[0] > .32*self.h and p[3]-p[1] < .15*self.h]
        pairs = [(min(p[0], q[0]), max(p[2], q[2])) for p in bars for q in bars
                 if 0 < q[1]-p[1] < .3*self.h and abs(p[0]-q[0])+abs(p[2]-q[2]) < .18*self.h]
        signs = [i for i, c in enumerate(word) if c == "="]
        if len(word) <= 14 and not word.endswith("=") or not signs or len(pairs) != len(signs):
            return [(start, stop, parts)]
        out, a, left = [], 0, float("-inf")
        for i, (x0, x1) in zip([*signs, len(word)], [*sorted(pairs), (float("inf"), 0)]):
            inside = [p for p in parts if left <= (p[0]+p[2])/2 < x0]
            if i > a and inside:
                out.append((start+a, start+i, inside))
            a, left = i+1, x1
        return out

    def note_label(self):
        """表注序号是行首抬高的小字母，OCR 常认错（c 读成 e）。"""
        m = _NOTE_LABEL.match(self.text)
        parts = sorted(p for p in self.parts if self._on_line(p) and p[1] < self.base)
        if not (m or _NOTE.fullmatch(self.text)) or len(parts) < 3:
            return
        body = next((i for i, p in enumerate(parts) if self._main(p) and p[3]-p[1] > .5*self.h), 0)
        label = parts[:body]
        if label and len(label) <= 2 and max(p[3] for p in label) < self.base-.15*self.h and (
                max(p[3] for p in label)-min(p[1] for p in label) > .2*self.h):
            yield 0, bool(m)*1, m[0] if m else _UNKNOWN_GLYPH, self.bounds(label)

    def flattened(self):
        """上下标被拉平或读错的词（T_SF、5T_N、⁵³Cr）：(起, 止, 原文字, 整词范围, 各上下标范围)。"""
        raised = {p for *_, ps in self.exponents() for p in ps}
        words = self._aligned()
        prose = [bool(_PROSE.fullmatch(self.text[a:b].strip(_EDGE_MARKS))) for a, b, _ in words]
        spelled = [p and bool(re.search(r"[a-z]{2}", self.text[a:b])) for p, (a, b, _) in zip(prose, words)]
        entries = [(i, *side) for i, w in enumerate(words) for side in self._sides(*w)]
        for i, start, stop, parts in entries:
            word = self.text[start:stop]
            core = word.strip(_EDGE_MARKS)
            if i and parts and re.fullmatch(r"\d", core) and self._stacked(parts):
                # 上下标叠排被读成单独的数字（A₂² 读成 A 2），与前面的字母一起裁。
                a, b, before = words[i-1]
                if re.fullmatch(r"\W?[A-Za-zα-ω]", self.text[a:b]):
                    body, parts = self._unpunctuated(start, stop, parts)
                    yield a, start+len(body), self.text[a:start+len(body)], self.bounds(
                        self._with_accents(before+parts)), [self.bounds(parts)]
                continue
            if i+1 < len(words) and stop == words[i][1] and re.fullmatch(r"\W?[A-Za-zα-ωΑ-Ω]\w{0,2}", word):
                a, b, after = words[i+1]
                if (after and parts and self._dropped(after) and not re.search(r"[,;.]$", self.text[a:b])
                        and max(p[2] for p in parts) <= min(p[0] for p in after)+.05*self.h):
                    yield start, b, self.text[start:b], self.bounds(self._with_accents(parts+after)), [self.bounds(after)]
                    continue
            primes = re.match(r"\W?[A-Za-z](['′]+|[\"″])", word)
            if primes and parts:
                wanted = 2 if primes[1] in '"″' else len(primes[1])
                if wanted == 1 and self._primes(sorted(parts)) == 2:
                    body, parts = self._unpunctuated(start, stop, parts)
                    yield start, start+len(body), body, self.bounds(parts), [self.bounds(parts)]
                    continue
            # 下标 ± 还在、前面的字母整个漏掉（Q̃± 读成 ±）。
            lost = word == "±" and len(parts) > 1 and self._main(min(parts)) and self._dropped(
                [p for p in sorted(parts)[1:] if not self._accent(p, [min(parts)])])
            if (_PICTOGRAPH.search(word) or lost) and parts:
                box = self.bounds(self._with_accents(parts))
                yield start, stop, word, box, [box]
                continue
            # 与英文单词连写的不裁，否则会把该翻译的词留成原文；结尾的运算符说明后面还有内容。
            # 短的“单词”也可能是带下标的变量（T_N0 读成 Tvo），由墨迹决定。
            doubtful = prose[i] and re.fullmatch(r"[∆Δ][A-Za-z0-9]", core) or prose[i] and len(core) <= 4 and re.match(r"[A-Zα-ωΑ-Ω]", core) and core[-1].isalpha() or (
                prose[i] and _SHORT_VARIABLE.fullmatch(core)) or (
                prose[i] and re.fullmatch(r"[A-Z][{}]", word.rstrip(".,;:")))
            if (core in ("Eq", "Eqs") or _SHORT_WORD.fullmatch(core) or prose[i] and not doubtful
                    or re.search(r"(?!exp|sin|cos|tan|log|max|min|d[xyz]{2}\b)[a-z]{3,}", word)
                    or word[-1] in "×±+−-=<>≈~"):
                continue
            if re.fullmatch(r"[α-ω][A-Za-z0-9]", core) and len(parts) == 1 and parts[0][2]-parts[0][0] > .8*self.h:
                # 字母与下标粘连成一块（ψ_k），比单个字母宽得多。
                box = self.bounds(parts)
                yield start, start+len(word.rstrip(".,;:")), word.rstrip(".,;:"), box, [box]
                continue
            # 整个位于基线以下的是下一行的墨迹。
            parts = sorted(p for p in parts if p[1] < self.base+.06*self.h)
            if not parts:
                continue
            # 首字母或末尾下标可能被误归给相邻的普通单词，按紧邻的墨迹收回。
            if i and spelled[i-1] and word[0].isalnum() and parts[0][3] < self.base-.2*self.h:
                parts = [p for p in words[i-1][2] if -2 <= parts[0][0]-p[2] < .12*self.h]+parts
                if parts[0][3] < self.base-.2*self.h and not word[0].isdigit():
                    continue
            if word[-1].isalnum() and i+1 < len(words) and spelled[i+1]:
                end = max(p[2] for p in parts)
                parts += [p for p in words[i+1][2] if -2 <= p[0]-end < .2*self.h
                          and self.base-.31*self.h < p[1] < self.base and p[3] > self.base+.09*self.h][:1]

            def dotted(p):
                """上方有点的是下标 i、j；分号由文字判断。"""
                return ";" not in word and any(
                    max(q[2]-q[0], q[3]-q[1]) < .15*self.h and 0 <= p[1]-q[3] < .12*self.h
                    and p[0]-1 <= (q[0]+q[2])/2 <= p[2]+.06*self.h for q in parts)

            def comma(p):
                if dotted(p):
                    return False
                # 逗号高约 .24 行高，下标 1 高约 .38；小号 c 与逗号一样矮，文字里没有逗号时较宽的才算下标。
                return self._comma(p) and p[3]-p[1] < .33*self.h and (p[2]-p[0] < .18*self.h or bool(re.search(r"[,;](?=.)", word))
                                         or p is parts[-1] and word[-1] in ",;")
            # 扫描行略有倾斜，下沉量以本词正文字符的底边为准。
            feet = [p[3] for p in parts if .48*self.h < p[3]-p[1] < .75*self.h and p[2]-p[0] > .3*self.h
                    and abs(p[3]-self.base) < .1*self.h]
            foot = min(self.base, median(feet)) if feet else self.base
            # 上下标粘连成一块、比任何字母都高（E_k^μ）。
            fused = [p for p in parts[1:] if re.fullmatch(r"(?!Eq)[A-Z][a-z]", core) and p[1] < self.base-.5*self.h
                     and p[3] > self.base+.12*self.h and .24*self.h < p[2]-p[0] < .45*self.h]
            scripts = fused if re.search(r"[₀-₉]", word) and not re.search(r"[A-Za-z]\d", word) else fused+[
                p for p in parts if p[1] > self.base-.34*self.h and p[3] > foot+.09*self.h
                and (.24*self.h < p[3]-p[1] < .5*self.h or p[3]-p[1] < .6*self.h and p[3] > foot+.2*self.h)  # 下标 f 较高
                and p[2]-p[0] > .09*self.h and not comma(p)]
            if not re.search(r"[⁰¹²³⁴-⁹]", word):
                scripts += [p for p in parts if p[3] < self.base-.2*self.h and p not in raised
                            and .28*self.h < p[3]-p[1] < .5*self.h and p[2]-p[0] > .1*self.h]
            if doubtful and scripts:
                # 要求首字是正文大小，后面全是下标或叠排的上下标。
                head, *rest = [p for p in self._unpunctuated(start, stop, parts)[1] if p[3]-p[1] > .2*self.h]
                if not self._main(head) or not rest or not (self._stacked(rest) or all(
                        p in scripts and p[3] > self.base for p in rest if not (
                            p[2]-p[0] < .2*self.h and p[3]-p[1] > .5*self.h))):
                    continue
            if scripts:
                body, parts = self._unpunctuated(start, stop, parts)
                yield start, start+len(body), body, self.bounds(self._with_accents(parts)), [
                    self.bounds([p]) for p in scripts]

    def trailing_marker(self):
        """行末整个漏掉的图例标记（“neutrons; ■”）；只认圆和方。"""
        parts = sorted(p for p in self.parts if self._on_line(p))
        if len(parts) < 4 or not re.search(r"[a-z)][;,]?$", self.text):
            return
        last, before = parts[-1], max(p[2] for p in parts[:-1])
        if (.3*self.h < last[3]-last[1] < .9*self.h and last[0]-before > .2*self.h
                and self._marker(last) != _UNKNOWN_GLYPH):
            yield len(self.text), self._marker(last), self.bounds([last])

    def missing_markers(self):
        # OCR may leave only the comma after a legend marker. Require both an
        # anomalous punctuation gap and an isolated, circular ink component.
        for match in re.finditer(r"\s+(?=,)", self.text):
            for p in self.parts:
                x, y, x1, y1, area = p
                w, h = x1-x, y1-y
                if not (.36*self.h < h < .72*self.h and .85 < w/h < 1.18
                        and abs(self.estimate(match.end())-x1) < .65*self.h):
                    continue
                if any(x-.22*self.h < q[2] <= x for q in self.parts):
                    continue
                fill = area/(w*h)
                if .12 < fill < .37 or .65 < fill < .86:
                    yield match.end(), "○" if fill < .4 else "●", self.bounds([p])
                    break


def _detect(page, detector, lines):
    if detector is None:
        return []
    pix = page.get_pixmap(dpi=300, colorspace=fitz.csRGB, alpha=False)
    rgb = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
    points = [fitz.Rect(box) for box in detector(rgb)]
    scaled = [fitz.Rect(*(v/_SCALE for v in box)) for box in points]
    rows = [fitz.Rect(l["box"]) for l in lines]

    def supported(boxes):
        return sum(any(_covers(row, box) and .25*row.height < box.height < 2*row.height
                       for row in rows) for box in boxes)

    return scaled if supported(scaled) > supported(points) else points


def _inline(page, line, detections, caption, maths, origins, unresolved, ids):
    text = _FUSED.sub(" ", line["text"])
    text = re.sub(r"\s{2,}(?=〈)", " ", text)
    text = re.sub(r"⁻(\d)", lambda m: "⁻"+m[1].translate(_SUPERSCRIPT), text)
    line = {**line, "text": text}
    hits = [r for r in detections if _covers(fitz.Rect(line["box"]), r)]
    matches = list(_EXPR.finditer(text))
    if (not caption and not matches and not hits and not _OMITTED.search(text) and not _SCRIPTED.search(text)
            and not _LETTER.search(text) and not _EMPTY_PAREN.search(text)
            and not _EXPONENT.search(text) and not _SPLIT_MINUS.search(text)
            and not re.search(r"[8=(↓{}]", text) and not _NOTE_LABEL.match(text)
            and not _NOTE.fullmatch(text)
            and not re.search(r"(?<!\w)[A-Z][a-zA-Z]{1,3}(?!\w)", text)
            and not any(_SHORT_VARIABLE.fullmatch(w.strip(_EDGE_MARKS)) for w in text.split()) and not _PICTOGRAPH.search(text)
            and all(_PROSE.fullmatch(w.strip(_EDGE_MARKS)) for w in text.split())):
        return text
    line = _tightened(page, line)
    ink = _Ink(page, line)
    # 大小写同形的单位（V² 读成 v²）按字高区分。
    for start, _, parts in ink._aligned() if re.search(r"(?<!\S)[vcswz]²", text) else ():
        if re.match(r"[vcswz]²", text[start:]) and parts and parts[0][3]-parts[0][1] > .5*ink.h:
            text = text[:start]+text[start].upper()+text[start+1:]
    spans = []
    for m in matches:
        found = ink.locate(*m.span())
        if not found:
            if m[0] not in ("T", "×", "±"):
                unresolved.append(m[0])
            continue
        box, origin = found
        if m[0] == "T" and (box.y1*_SCALE-ink.y < ink.base+.08*ink.h or box.width < .72*ink.rect.height):
            continue
        spans.append((*m.span(), m[0], box, origin))
    for start, stop, raw, box in ink.scripted():
        spans = [s for s in spans if s[1] <= start or s[0] >= stop]
        spans.append((start, stop, raw, box, "script_geometry"))
    for start, stop, raw, box in ink.accented():
        spans = [s for s in spans if s[1] <= start or s[0] >= stop]
        spans.append((start, stop, raw, box, "accent_geometry"))
    for idx, marker, box in ink.omitted():
        spans.append((idx, idx, marker, box, "omitted_glyph"))
    for start, stop, raw, box in ink.deltas():
        if not any(a < stop and b > start for a, b, *_ in spans):
            spans.append((start, stop, raw, box, "delta_topology"))
    for start, stop, raw, box, fraction in ink.compounds():
        if any(_covers(s[3], fraction) for s in spans):
            continue  # 已经单独裁出
        spans = [s for s in spans if s[1] <= start or s[0] >= stop]
        spans.append((start, stop, raw, box, "compound_geometry"))
    for start, stop, raw, box, scripts in ink.flattened():
        if all(any((s[3]+(-.5, -.5, .5, .5)).contains(b) for s in spans) for b in scripts):
            continue  # 上下标都已在裁片里
        spans = [s for s in spans if s[1] <= start or s[0] >= stop]
        spans.append((start, stop, raw, box, "script_geometry"))
    for start, stop, raw, box in ink.note_label():
        spans = [s for s in spans if s[1] <= start or s[0] >= stop]
        spans.append((start, stop, raw, box, "script_geometry"))
    if caption:
        for idx, marker, box in ink.trailing_marker():
            if not any(_covers(s[3], box) for s in spans):
                spans.append((idx, idx, marker, box, "omitted_glyph"))
    for hit in hits:
        # A detector may join several operands. Never take a free-form OCR
        # substring just because a prediction intersects a neighbouring word.
        for m in re.finditer(r"(?<!\w)[A-Za-z](?:\s*[+\-*/×−]\s*(?:[A-Za-z]|\d+))*(?!\w)", text):
            if any(a < m.end() and b > m.start() for a, b, *_ in spans):
                continue
            words = [r for a, b, r in ink.words if a < m.end() and b > m.start()]
            center = (_cx(_union(words)) if words else
                      (ink.estimate(m.start())+ink.estimate(m.end())+2*ink.x)/(2*_SCALE))
            if hit.x0 <= center <= hit.x1 and hit.width <= ink.h/_SCALE * (len(m[0])+1):
                found = ink.locate(*m.span(), hit)
                if found:
                    spans.append((*m.span(), m[0], found[0], "mfd"))
    if caption and not ink._aligned():
        for idx, marker, box in ink.missing_markers():
            if not any(a < idx < b for a, b, *_ in spans):
                spans.append((idx, idx, marker, box, "legend_geometry"))
    # 整数指数写成上标文字，可复制也能参与数值校验；分数指数没有对应字符，裁原图。
    scripts = [(m.start(), m.end(), "⁻") for m in _SPLIT_MINUS.finditer(text)]
    for start, stop, raw, parts in ink.exponents():
        if "/" in raw:
            if not any(a < stop and b > start for a, b, *_ in spans):
                spans.append((start, stop, raw, ink.bounds(parts), "exponent_geometry"))
        else:
            scripts.append((start, stop, raw.translate(_SUPERSCRIPT)))
    spans += [(a, b, raised, None, "") for a, b, raised in scripts
              if not any(s[0] < b and s[1] > a for s in spans)]
    out, pos = [], 0
    for start, stop, raw, box, origin in sorted(spans, key=lambda s: (s[0], s[1])):
        if start < pos:
            continue
        if box is None:
            out.extend((text[pos:start], raw))
            pos = stop
            continue
        png, w, h = render_transparent_crop(page, tuple(box), pad_pt=.24)
        baseline = (ink.base+ink.y)/_SCALE
        offset = box.y1 + (h-box.height)/2 - baseline
        token = f"[MATH_{next(ids):03d}]"
        maths.append(InlineMathCrop(token, tuple(box), w, h, offset, png, raw,
                                    confidence=float(line.get("confidence", 1))))
        origins.append(origin)
        out.extend((text[pos:start], token))
        pos = stop
    return "".join(out) + text[pos:]


def _rejoined(page, lines):
    """同一行被 OCR 切成两段时并回一行；中间有漏掉的墨迹就留两个空格，交给 omitted 去找。"""
    out = []
    for line in lines:
        last = out[-1] if out else None
        if last and last.get("horizontal", True) and line.get("horizontal", True):
            a, b = fitz.Rect(last["box"]), fitz.Rect(line["box"])
            h = min(a.height, b.height)
            overlap, gap = min(a.y1, b.y1)-max(a.y0, b.y0), b.x0-a.x1
            if overlap > .6*h and b.x0 > a.x0 and -.5*h < gap < 2.5*h:
                space = " "
                if gap > .4*h:
                    pix = page.get_pixmap(clip=fitz.Rect(a.x1+.5, max(a.y0, b.y0), b.x0-.5, min(a.y1, b.y1)),
                                          dpi=300, colorspace=fitz.csGRAY, alpha=False)
                    gray = np.frombuffer(pix.samples, np.uint8)
                    space = "  " if (gray < 128).sum() > .02*(h*_SCALE)**2 else " "
                elif gap < 0 and b.height < .8*a.height:
                    space = ""  # 单独成框的下标
                keys = {key: value for key, value in last.items() if key != "words"}
                out[-1] = {**keys, "text": last["text"]+space+line["text"], "box": tuple(a | b)}
                continue
        out.append(line)
    return out


def _rotated_table_areas(areas, lines):
    """Short numeric cells can have horizontal OCR flags even in a vertical table."""
    rotated = set()
    anchors = [fitz.Rect(line["box"]) for line in lines if not line.get("horizontal", True)]
    for area in areas:
        if area["label"] != "table_footnote":
            continue
        box = fitz.Rect(area["box"])
        if box.height < 4 * box.width:
            continue
        if sum(_covers(box, anchor) for anchor in anchors) >= 2:
            rotated.add(tuple(area["box"]))
    return rotated


def _is_vertical(lines, boxes):
    """整块是否竖排。OCR 常把句尾短行误标为非水平，不能因此保留整段英文、漏掉翻译。"""
    if any(box.height > 3*box.width for box in boxes):
        return True
    upright = [line.get("horizontal", True) for line in lines]
    if any(ok and box.width > 3*box.height for ok, box in zip(upright, boxes)):
        return False
    return any(not ok and box.width < 1.5*box.height for ok, box in zip(upright, boxes))


def _coalesce_non_horizontal_blocks(page, blocks: list[ScanBlock], columns: Sequence[BBox]) -> list[ScanBlock]:
    """Join connected same-column crops only if the entire rectangle is unoccupied."""
    pending = {index for index, block in enumerate(blocks)
               if block.preserved and block.evidence.get("preservation_reason") == "non_horizontal"}
    if len(pending) < 2:
        return blocks
    boxes = [fitz.Rect(block.box) for block in blocks]
    merged = {}
    removed = set()
    while pending:
        first = min(pending)
        column = blocks[first].column_index
        width = fitz.Rect(columns[column]).width if 0 <= column < len(columns) else page.rect.width
        gap = max(16., min(24., width * .07))
        cluster = {first}
        pending.remove(first)
        frontier = [first]
        while frontier:
            near = boxes[frontier.pop()] + (-gap, -gap, gap, gap)
            neighbours = {index for index in pending if blocks[index].column_index == column
                          and near.intersects(boxes[index])}
            pending.difference_update(neighbours)
            cluster.update(neighbours)
            frontier.extend(neighbours)
        if len(cluster) < 2:
            continue
        bounds = _union(boxes[index] for index in cluster)
        overlaps = (bounds & box for index, box in enumerate(boxes) if index not in cluster)
        if any(overlap.width > 2 and overlap.height > 2 for overlap in overlaps):
            continue
        members = [blocks[index] for index in sorted(cluster)]
        ocr_boxes = [box for block in members for box in block.evidence.get("ocr_boxes", ())]
        evidence = dict(preservation_reason="non_horizontal", crop_source="native_crop",
                        coalesced_count=len(members), ocr_boxes=ocr_boxes, ocr_line_count=len(ocr_boxes))
        merged[first] = ScanBlock(
            blocks[first].id, blocks[first].page_number, column, first, "table_plate", tuple(bounds),
            "\n".join(block.source_text for block in members), preserved=True, evidence=evidence,
            crop_png=render_opaque_crop(page, tuple(bounds), pad_pt=0))
        removed.update(cluster - {first})
    if not merged:
        return blocks
    kept = (merged.get(index, block) for index, block in enumerate(blocks) if index not in removed)
    return [replace(block, reading_order=order, id=f"P{block.page_number+1}-B{order+1:02d}")
            for order, block in enumerate(kept)]


class LocalOnnxPerception:
    """Consume local ONNX outputs without loading models or opening a translation job."""

    def extract_page(self, page, ocr_lines: list[dict], doclayout_areas: list[dict], *,
                     page_number: int = 0, reference_boxes: Sequence[BBox] = (),
                     mfd_detector: Detector | None = None) -> ScanPageIR:
        lines = [{**line, "text": line["text"].strip()} for line in ocr_lines if line["text"].strip()]
        items = _classify(page, lines, doclayout_areas, [fitz.Rect(r) for r in reference_boxes])
        columns = _columns(items, page.rect)
        groups = _paragraphs(_toc(list(_ordered(items))))
        rotated_tables = _rotated_table_areas(doclayout_areas, lines)
        detections = _detect(page, mfd_detector, lines)
        blocks = []
        unresolved = []
        ids = count(1)
        for order, item in enumerate(groups):
            label = item.area.get("label", "")
            plate = item.kind in _PLATES.values()
            line_boxes = [fitz.Rect(line["box"]) for line in item.lines]
            vertical = _is_vertical(item.lines, line_boxes)
            if (item.kind == "footnote" and label == "table_footnote" and tuple(item.area["box"]) in rotated_tables
                    and all(box.width <= 1.2 * box.height for box in line_boxes)):
                vertical = True
            preserve = vertical or plate or item.kind in ("header_footer", "reference_block")
            origins, maths, processed = [], [], []
            missing = []
            for line in item.lines if preserve else _rejoined(page, item.lines):
                text = line["text"] if preserve else _inline(
                    page, line, detections, item.kind == "caption", maths, origins, missing, ids)
                processed.append({"text": text})
            unresolved.extend(missing)
            sources = item.lines + item.auxiliary
            evidence = {
                "doclayout_label": label,
                "doclayout_confidence": float(item.area.get("confidence", 0)),
                "ocr_line_count": len(sources),
                "ocr_mean_confidence": mean(float(l.get("confidence", 1)) for l in sources) if sources else 0.,
                "ocr_boxes": [list(map(float, l["box"])) for l in sources],
                "math_sources": origins,
                "unresolved_math": missing,
            }
            if item.number and item.auxiliary:
                evidence["toc_page_box"] = list(map(float, item.auxiliary[-1]["box"]))
            if plate:
                evidence["crop_source"] = "native_crop"
            if vertical:
                evidence["preservation_reason"] = "non_horizontal"
            sizes = [min(box.height, box.width) for box in line_boxes]
            size = median(sizes)*.88 if sizes else 9.5
            blocks.append(ScanBlock(
                f"P{page_number+1}-B{order+1:02d}", page_number, item.col, order,
                item.kind, tuple(item.box), join_ocr_lines(processed), inline_maths=maths,
                crop_png=render_opaque_crop(page, tuple(item.box), pad_pt=0) if plate else b"",
                font_size_pt=size, toc_page_num=item.number, toc_indent_level=item.level,
                preserved=preserve, evidence=evidence))
        blocks = _coalesce_non_horizontal_blocks(page, blocks, columns)
        kinds = {b.kind for b in blocks} - {"header_footer"}
        return ScanPageIR(page_number, page.rect.width, page.rect.height, columns, blocks,
                          kinds == {"reference_block"},
                          {"ocr_line_count": len(lines), "mfd_count": len(detections),
                           "unresolved_math": unresolved})
