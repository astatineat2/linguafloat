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
        elif _NUMBER.search(text) and _display(text) and r.x1 > width*.4:
            kind = "display_equation"
        else:
            kind = "paragraph"
        items.append(_Item(r, kind, [line], owner))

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
                and not (item.kind == "caption" and _CAPTION.match(item.text))):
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
)


def _word_spans(line):
    pos = 0
    for word in line.get("words") or ():
        token = word["text"].strip()
        idx = line["text"].find(token, pos)
        if idx >= 0 and token:
            pos = idx + len(token)
            yield idx, pos, fitz.Rect(word["box"])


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

    def _edge(self, idx, left):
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
            left, right = self._edge(start, True), self._edge(stop, False)
            origin = "ink"
        # Two horizontal strokes give a much stronger anchor than estimated
        # advances, especially when OCR omitted a subscript just before '='.
        raw = self.text[start:stop]
        if raw == "×":
            crosses = [p for p in self.parts if .8 < (p[2]-p[0])/(p[3]-p[1]) < 1.25
                       and .35*self.h < p[2]-p[0] < .85*self.h
                       and left <= (p[0]+p[2])/2 <= right]
            if len(crosses) == 1:
                return self.bounds(crosses), origin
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
        if start and self.text[start-1] in "')]”" and len(parts) > 1 and parts[0][2]-parts[0][0] < .2*self.h:
            parts.pop(0)
        if self.text[stop:stop+1] in (".", ",", ";", ":"):
            while len(parts) > 1 and parts[-1][2]-parts[-1][0] < .2*self.h and (
                    parts[-1][3]-parts[-1][1] < .29*self.h and parts[-1][1] > self.base-.25*self.h):
                parts.pop()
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

    def bounds(self, parts):
        return fitz.Rect((self.x+min(p[0] for p in parts))/_SCALE,
                         (self.y+min(p[1] for p in parts))/_SCALE,
                         (self.x+max(p[2] for p in parts))/_SCALE,
                         (self.y+max(p[3] for p in parts))/_SCALE)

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
    text = line["text"]
    hits = [r for r in detections if _covers(fitz.Rect(line["box"]), r)]
    matches = list(_EXPR.finditer(text))
    if not matches and not hits and not (caption and re.search(r"\s,", text)):
        return text
    ink = _Ink(page, line)
    spans = []
    for m in matches:
        found = ink.locate(*m.span())
        if not found:
            if m[0] != "T":
                unresolved.append(m[0])
            continue
        box, origin = found
        if m[0] == "T" and (box.y1*_SCALE-ink.y < ink.base+.08*ink.h or box.width < .72*ink.rect.height):
            continue
        spans.append((*m.span(), m[0], box, origin))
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
    if caption:
        for idx, marker, box in ink.missing_markers():
            if not any(a < idx < b for a, b, *_ in spans):
                spans.append((idx, idx, marker, box, "legend_geometry"))
    out, pos = [], 0
    for start, stop, raw, box, origin in sorted(spans, key=lambda s: (s[0], s[1])):
        if start < pos:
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
            vertical = any(not line.get("horizontal", True) or box.height > 3 * box.width
                           for line, box in zip(item.lines, line_boxes))
            if (item.kind == "footnote" and label == "table_footnote" and tuple(item.area["box"]) in rotated_tables
                    and all(box.width <= 1.2 * box.height for box in line_boxes)):
                vertical = True
            preserve = vertical or plate or item.kind in ("header_footer", "reference_block")
            origins, maths, processed = [], [], []
            missing = []
            for line in item.lines:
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
