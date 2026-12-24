"""Translate the scan IR and flow it into independent, paper-sized reading panels."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import copy
from dataclasses import dataclass, replace
from itertools import groupby
import re
from types import SimpleNamespace
import unicodedata

import pymupdf as fitz

from .document_core import Cancelled, DocumentError, JobControl
from .document_fonts import FontPolicyError
from .document_graphic_layout import GraphicFontMetrics
from .document_graphics import graphic_font_resolver
from .document_scan_ir import InlineMathCrop, ScanBlock, ScanPageIR, render_opaque_crop
from .document_scan_sentences import join_across_pages, join_within_page
from .document_scan_validation import (
    MATH_TOKEN_RE, normalize_scan_glyphs, validate_math_placeholders_text as validate_math_placeholders,
    validate_scan_translation as _validate_translation, validate_scan_values,
)


_PLATES = {"figure", "table", "table_plate", "display_equation"}
_PROTECTED = _PLATES | {"reference_block", "header_footer"}
_NUMBER = re.compile(
    r"(?:\d+(?:\.\d+)?|(?=[MDCLXVI])M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3}))", re.I)


class _Rejected(DocumentError):
    """Only a rejected candidate merits a constrained second request."""


# 模型反复译错的近形术语：(原文, 译文里的误译, 原文确有此义的依据, 正确译法)。
_CONFUSED_TERMS = (
    (r"muffin[- ]?tin", r"平面波", r"plane[- ]wave", "muffin-tin 是“松饼锡（势）”，不是缀加平面波"),
    (r"commensurate|commensura", r"共格", r"coheren", "commensurate/incommensurate 是“公度/非公度”"),
)
# 换行连字符留在了人名里（So-nin）；复合词后缀和姓氏前缀除外。
_BROKEN_NAME = re.compile(r"(?<![A-Za-z-])([A-Z][a-z]+)-(?!(?:type|like|rich|based|free|doped|van|von|de|der|del|ray|"
                          r"field|wave|state|phase|spin|axis|plane)\b)([a-z]{2,})(?![A-Za-z-])")


def _rejoin_names(source, value):
    """中文译文里保留的英文人名不应带有原文换行处的连字符。"""
    return _BROKEN_NAME.sub(lambda m: m[1]+m[2] if m[0] in source else m[0], value)


# 同一术语只用一种写法：(原文, 模型用过的其他译法, 统一写法)。
_UNIFIED_TERMS = (
    (r"N[ée]el", r"(?:奈尔|尼尔|奈耳|内尔)", "Néel"),
    (r"spin[- ]flip\s+transition", r"自旋翻转跃迁", "自旋翻转转变"),
)


def _unify_terms(source, value):
    """逐段翻译时同一术语会有几种译法，译后统一。"""
    for term, variants, wanted in _UNIFIED_TERMS:
        if re.search(term, source, re.I):
            value = re.sub(variants, wanted, value)
            if re.match("[A-Z]", wanted):  # 西文与汉字之间留空格
                value = re.sub(rf"(?<=[\u4e00-\u9fff]){wanted}", f" {wanted}", value)
                value = re.sub(rf"{wanted}(?=[\u4e00-\u9fff])", f"{wanted} ", value)
    return value


def _validate(block, value):
    valid, detail = _validate_translation(block, value)
    if not valid:
        raise _Rejected(detail)
    for term, wrong, allowed, hint in _CONFUSED_TERMS:
        if (re.search(term, block.source_text, re.I) and re.search(wrong, value)
                and not re.search(allowed, block.source_text, re.I)):
            raise _Rejected(f"术语误译：{hint}")
    return detail


def _translate_block(block, translator):
    context = "忠实翻译这段学术文献，保留科学记号、数值和单位。"
    if block.kind == "caption":
        context += "保留图表编号（Fig. 11 → 图 11，TABLE VII → 表 VII）以及所有 [MATH_NNN] 标记。"
    if block.kind == "toc_entry":
        context += "只翻译目录标题，保留章节编号，不添加页码或引导点。"
    if block.inline_maths:
        context += ("逐字保留每个 [MATH_NNN] 占位符，禁止翻译、删除、重复或改动括号、字母、下划线和数字。"
                    "按中文语法将各标记放在自然且对应的位置。")
    fragment = getattr(translator, "translate_fragment", None)
    control = getattr(translator, "control", None)
    checked = review = rejected_draft = None
    if hasattr(translator, "location"):
        translator.location = f"扫描 PDF 第 {block.page_number + 1} 页，块 {block.id}"

    def validate(value):
        nonlocal checked, review, rejected_draft
        try:
            review = _validate(block, value)
        except _Rejected:
            rejected_draft = value if isinstance(value, str) else ""
            raise
        checked = value

    correction = ""
    for attempt in range(3):
        if control is not None:
            control.checkpoint()
        try:
            if fragment:
                value = fragment(block.source_text, correction+context, part=f"扫描学术排版 {block.kind}",
                                 validate=validate)
            else:
                value = translator.translate(block.source_text)
            # A shared in-flight answer may never have invoked our callback.
            if checked is None or checked != value:
                validate(value)
            block.translated_text = _unify_terms(
                block.source_text, _rejoin_names(block.source_text, value.strip()))
            if review:
                block.evidence["quantity_review"] = review
            return
        except _Rejected as exc:
            if attempt == 2:
                raise
            draft_note = f" 上一版被拒译文：「{rejected_draft.strip()[:260]}」" if rejected_draft else ""
            correction = (
                f"【第 {attempt + 1} 次强制纠错】校验失败：{exc}{draft_note} "
                "请直接修正上述问题并重新输出完整中文译文，严禁复犯："
                "(1) 禁止重复出现任何 [MATH_NNN] 占位符，再次提及同一变量请改用“该量/前者/后者”；"
                "(2) 禁止将英文词（如 unity、one、first、factor of N）改写为原文未出现的阿拉伯数字 1 或分数 1/N（请译为“单位值/一/首次/缩小 N 倍”）；"
                "(3) 章节编号（如 Sec. II.B.2）原样保留点号与数字，不拆改；"
                "(4) 严禁擅自补全残缺符号中的阿拉伯数字（如把 S3/S, 补成 S3/S1）。"
            )


def translate_scan_ir(page_ir: ScanPageIR, translator, emit=None, *,
                      page_label: str = "") -> tuple[ScanPageIR, list[dict]]:
    """Keep the input reusable and collect failures in source order, independent of timing."""
    blocks = []
    pending = []
    for original in page_ir.blocks:
        b = replace(original, translated_text="", evidence=original.evidence.copy())
        b.evidence.pop("quantity_review", None)
        blocks.append(b)
        text = unicodedata.normalize("NFKC", b.source_text).strip(" \n\t().[]、")
        if b.preserved or b.kind in _PROTECTED or not any(c.isalnum() for c in text) or _NUMBER.fullmatch(text):
            b.preserved = True
        else:
            pending.append(b)

    failures = {}
    if pending:
        cap = getattr(getattr(translator, "gate", None), "maximum", 8) or 8
        workers = max(1, min(8, int(cap), len(pending)))
        label = page_label or f"第 {page_ir.page_number + 1} 页"
        with ThreadPoolExecutor(max_workers=workers) as pool:
            work = {pool.submit(_translate_block, b, translator): b for b in pending}
            try:
                for done, future in enumerate(as_completed(work), 1):
                    b = work[future]
                    try:
                        future.result()
                    except Cancelled:
                        raise
                    except Exception as exc:
                        failures[b.id] = dict(id=b.id, status="untranslated", box=list(b.box), coordinates="top-left",
                                              reason=str(exc) or type(exc).__name__, block_id=b.id)
                    if emit:
                        emit(dict(type="progress", stage="翻译中", stage_key=f"scan-{page_ir.page_number}",
                                  work_done=done, work_total=len(work), value=None,
                                  message=f"{label}，学术排版翻译 {done}/{len(work)}"))
            finally:
                for future in work:
                    future.cancel()
    return replace(page_ir, blocks=blocks), [failures[b.id] for b in pending if b.id in failures]


_INK = (.12, .12, .12)
_MUTED = (.42, .42, .42)
_RED = (198/255, 40/255, 40/255)


@dataclass(frozen=True)
class _Style:
    size: float
    leading: float
    before: float
    after: float
    color: tuple = _INK


_STYLES = {
    "title": _Style(13.5, 1.35, 0, 10),
    "heading": _Style(11, 1.35, 8, 4),
    "caption": _Style(8.5, 1.38, 5, 5),
    "footnote": _Style(8, 1.35, 0, 2, (.22, .22, .22)),
    "toc_entry": _Style(9, 1.32, 0, 2.5),
    "reference_block": _Style(8.2, 1.35, 0, 3, _MUTED),
}

_COMPACT_STYLES = {
    **_STYLES,
    "heading": _Style(9.8, 1.30, 6, 3),
    "caption": _Style(7.8, 1.30, 3.5, 4),
    "footnote": _Style(7.5, 1.28, 0, 2, (.22, .22, .22)),
    "toc_entry": _Style(8, 1.24, 0, 1.8),
}


class _Font:
    """Use the same advances for wrapping and painting, including mixed selected faces."""

    def __init__(self, builtin, resolver, text, warnings):
        self.resolver = resolver
        self.metrics = builtin
        self.missing = {}
        if resolver is not None:
            try:
                self.metrics = GraphicFontMetrics(resolver, text)
            except FontPolicyError as exc:
                warnings.append(f"改用内置字体排版本段，{exc}")
                self.resolver = None
        if self.resolver is None:
            text = normalize_scan_glyphs(text, builtin, scripts_fallback=True)
            for char in sorted(set(text)):
                if not char.isspace() and not builtin.has_glyph(ord(char), fallback=True):
                    code = f"U+{ord(char):04X}"
                    warnings.append(f"缺少字形 {code}，保留字符编码")
                    self.missing[ord(char)] = f"[{code}]"
        self.text = text

    def width(self, text, size):
        return self.metrics.text_length(text.translate(self.missing) if self.missing else text, fontsize=size)

    def draw(self, page, x, baseline, text, size, color):
        if not text:
            return
        if self.resolver is not None:
            self.resolver.draw_line(page, (x, baseline), text, fontsize=size, color=color)
        elif any(not self.metrics.has_glyph(ord(c)) for c in text):
            # TextWriter can use MuPDF's supplementary symbol fonts. Preserve
            # astral characters even when the fallback cmap cannot round-trip.
            from .document_fonts import _actual_text
            writer = fitz.TextWriter(page.rect)
            writer.append((x, baseline), text.translate(self.missing), font=self.metrics, fontsize=size)
            writer.write_text(page, color=color)
            stream = page.get_contents()[-1]
            page.parent.update_stream(stream, _actual_text(page.parent.xref_stream(stream), text))
        else:
            if not any(item[4] == "LFReading" for item in page.get_fonts()):
                page.insert_font(fontname="LFReading", fontbuffer=self.metrics.buffer)
            page.insert_text((x, baseline), text, fontname="LFReading", fontsize=size, color=color)


# Keep a decimal, exponent, identifier or hyphenated word together whenever it fits.
# 带重音的字母也算词内字符，否则 Néel、Ström 会从中间断开。
_TOKENS = re.compile(MATH_TOKEN_RE.pattern + r"|\n|[^\S\n]+|[A-Za-zÀ-ÖØ-öø-ɏ\u0300-\u036f0-9_⁰¹²³⁴-⁹⁺⁻₀-₉]+(?:[.,'/+-][A-Za-zÀ-ÖØ-öø-ɏ\u0300-\u036f0-9_⁰¹²³⁴-⁹⁺⁻₀-₉]+)*|.")
# 避头尾：收尾标点不落在行首，起始括号不落在行尾。
_CLOSING = frozenset("，。、；：！？）】》〉」』”’%),.;:!?]")
_OPENING = frozenset("（【《〈「『“‘([")


@dataclass
class _Run:
    text: str
    width: float
    crop: InlineMathCrop | None = None
    height: float = 0
    offset: float = 0


@dataclass
class _Line:
    runs: list[_Run]
    width: float
    ascent: float
    descent: float

    def paint(self, page, x, baseline, font, style):
        for run in self.runs:
            if run.crop:
                bottom = baseline + run.offset
                rect = fitz.Rect(x + 1, bottom - run.height, x + run.width - 1, bottom)
                page.insert_image(rect, stream=run.crop.png_bytes, keep_proportion=True)
            else:
                font.draw(page, x, baseline, run.text, style.size, style.color)
            x += run.width


def _wrap(font, size, maths, width, hanging):
    crops = {m.id: m for m in maths}
    runs = []
    used = 0.
    limit = width

    def finish():
        nonlocal runs, used, limit
        ascent = max(.82, font.metrics.ascender)*size
        descent = max(.24, -font.metrics.descender)*size
        for run in runs:
            ascent = max(ascent, run.height - run.offset)
            descent = max(descent, run.offset)
        line = _Line(runs, used, ascent, descent)
        runs, used, limit = [], 0., width - hanging
        return line

    def measure(token):
        crop = crops.get(token)
        if not crop:
            return font.width(token, size)
        if crop.width_pt <= 0 or crop.height_pt <= 0:
            return 0.
        return crop.width_pt*min(1., max(size*1.9, 16)/crop.height_pt) + 2

    def blank(token):
        return token.isspace() and token != "\n"

    tokens = [match[0] for match in _TOKENS.finditer(font.text)]
    glued = 0
    for index, token in enumerate(tokens):
        if index >= glued:
            # 起始括号、正文和紧随的收尾标点作为一组换行；一整行也放不下时照旧逐个排。
            end = index
            while end < len(tokens)-1 and (tokens[end] in _OPENING or end > index and blank(tokens[end])):
                end += 1
            end += 1
            while end < len(tokens) and (tokens[end] in _CLOSING or blank(tokens[end])
                                         and end+1 < len(tokens) and tokens[end+1] in _CLOSING):
                end += 1
            glued = end
            if end-index > 1 and runs and "\n" not in tokens[index:end]:
                group = sum(measure(t) for t in tokens[index:end])
                if used + group > limit and group <= width - hanging:
                    yield finish()
        if token == "\n":
            if runs:
                yield finish()
            continue
        crop = crops.get(token)
        if crop:
            if crop.width_pt <= 0 or crop.height_pt <= 0 or limit <= 2:
                continue
            # Positive offsets put the bottom *below* the baseline. The same
            # uniform scale applies to the signed offset and both dimensions.
            scale = min(1., max(size*1.9, 16)/crop.height_pt)
            if runs and used + crop.width_pt*scale + 2 > limit:
                yield finish()
            if limit <= 2:
                continue
            # Only an image wider than a whole empty line needs a width cap.
            # After wrapping a TOC title, that line has a hanging indent.
            scale = min(scale, (limit-2)/crop.width_pt)
            run = _Run(token, crop.width_pt*scale+2, crop, crop.height_pt*scale, crop.baseline_offset_pt*scale)
            runs.append(run)
            used += run.width
            continue
        advance = font.width(token, size)
        if runs and used + advance > limit:
            yield finish()
        if not runs and token.isspace():
            continue
        for part in (token if advance > limit else (token,)):
            w = advance if part == token else font.width(part, size)
            if runs and used + w > limit:
                yield finish()
            if runs and not runs[-1].crop:
                runs[-1].text += part
                runs[-1].width += w
            else:
                runs.append(_Run(part, w))
            used += w
    if runs:
        yield finish()


class _Panel:
    top = 34.

    def __init__(self, doc, source, ir, columns, target, resolver, control):
        self.doc, self.source, self.ir = doc, source, ir
        self.control = control
        self.margin, self.gutter = max(24., ir.width*.045), 16.
        if columns is None:
            enough_space = ir.width - 2*self.margin - self.gutter >= 240
            mapped = any(block.kind != "header_footer" and block.column_index in (0, 1) for block in ir.blocks)
            columns = 2 if len(ir.columns) >= 2 and enough_space and mapped else 1
        self.columns = columns
        self.source_columns = columns == 2 and len(ir.columns) >= 2
        if not self.source_columns:
            self.margin, self.gutter = max(28., ir.width*.055), 18.
        self.bottom = ir.height - 30
        self.full_width = ir.width - 2*self.margin
        self.column_width = (self.full_width - (columns-1)*self.gutter)/columns
        if self.column_width < 40 or self.bottom-self.top < 32:
            raise ValueError("扫描页需要足够的可打印空间和一栏或两栏布局")
        self.builtin = fitz.Font({"ja": "japan", "ko": "korea"}.get(target, "china-s"))
        self.resolver = resolver
        self.placed, self.warnings, self.bands = [], [], []
        self.headers = [b for b in ir.blocks if b.kind == "header_footer"]
        self.position(0, -1, self.top)

    def font(self, text):
        return _Font(self.builtin, self.resolver, text, self.warnings)

    def checkpoint(self):
        if self.control is not None:
            self.control.checkpoint()

    def position(self, page_index, column, cursor):
        self.checkpoint()
        self.column = column
        self.width = self.full_width if column == -1 else self.column_width
        self.left = self.margin + (self.column_width+self.gutter if column == 1 else 0)
        self.right = self.left + self.width
        self.y = cursor
        if page_index == len(self.doc):
            self.page = self.doc.new_page(width=self.ir.width, height=self.ir.height)
            self.header()
        elif page_index != self.page.number:
            self.page = self.doc[page_index]

    def advance(self, required):
        if required > self.bottom-self.top:
            raise ValueError("扫描页可打印高度不足以容纳单行内容")
        if self.continuous and self.column == 0 and self.band_top + required <= self.bottom:
            self.left_end = self.y
            self.position(self.page.number, 1, self.band_top)
        else:
            self.band_top = self.left_end = self.top
            self.position(self.page.number+1, 0 if self.continuous else self.column, self.top)

    def record(self, b, box, text="", size=None):
        item = dict(block_id=b.id, kind=b.kind, page=self.ir.page_number+1, box=list(b.box),
                    render_page_index=self.page.number, render_box=list(box), text=text)
        if size:
            item["size"] = size
        if b.evidence.get("quantity_review"):
            item["quantity_review"] = b.evidence["quantity_review"]
        self.placed.append(item)

    def header(self):
        right = self.ir.width - self.margin
        self.page.draw_line((self.margin, 26), (right, 26), width=.4, color=(.82, .82, .82))
        if self.page.number:
            badge = f"第 {self.ir.page_number+1} 页（续 {self.page.number+1}）"
            font = self.font(badge)
            right -= font.width(badge, 7.5)
            font.draw(self.page, right, 17, badge, 7.5, _MUTED)
            right -= 9
        x = self.margin
        for i, b in enumerate(self.headers):
            font = self.font(" ".join(b.source_text.split()))
            text = font.text
            remaining = len(self.headers)-i-1
            limit = right - x - remaining*18
            if font.width(text, 7.5) > limit:
                while text and font.width(text+"…", 7.5) > limit:
                    text = text[:-1]
                text += "…"
            if x + font.width(text, 7.5) > right:
                self.warnings.append(f"页眉空间不足 {b.id}")
                continue
            font.draw(self.page, x, 17, text, 7.5, _MUTED)
            end = x + font.width(text, 7.5)
            self.record(b, (x, 9, end, 20), text, 7.5)
            x = end + 9

    def failure_frame(self, b, rect):
        self.page.draw_rect(rect, color=_RED, width=.6)
        title = f"未翻译 {b.id}"
        font = self.font(title)
        size = min(7.5, (self.width-8)/font.width(title, 1))
        font.draw(self.page, self.left+4, rect.y0+10, title, size, _RED)

    def plate(self, b, failed=False):
        box = fitz.Rect(b.box)
        if not b.crop_png:
            box &= self.source.rect
        if box.is_empty or box.width <= 0 or box.height <= 0:
            if b.source_text:
                self.warnings.append(f"{b.id} 裁剪框无效，保留原文文字")
                self.prose(b, b.source_text, False, failed=failed)
            else:
                self.warnings.append(f"{b.id} 裁剪框无效且无原文，已跳过")
            return
        png = b.crop_png or render_opaque_crop(self.source, b.box, dpi=250, pad_pt=0)
        available = self.bottom-self.top
        padding, label = (4, 12) if failed else (0, 0)
        max_scale = 1.05 if self.columns == 2 else 1.15
        max_height = available * (.85 if self.source_columns else .78)
        scale = min(max_scale, (self.width-2*padding)/box.width,
                    min(max_height, available-label-2*padding)/box.height)
        w, h = box.width*scale, box.height*scale
        height = min(h + label + 2*padding, available)
        if self.y + height > self.bottom:
            self.advance(height)
        x = self.left + (self.width-w)/2
        y = self.y + padding + label
        rect = fitz.Rect(x, y, x+w, y+h)
        self.page.insert_image(rect, stream=png, keep_proportion=True)
        if failed:
            rect = fitz.Rect(self.left, self.y, self.right, self.y+height)
            self.failure_frame(b, rect)
        elif b.kind in ("figure", "table"):
            self.page.draw_rect(rect, color=(.86, .86, .86), width=.3)
        self.record(b, rect)
        self.y += height + 6

    def toc_number(self, font, number, size, x, baseline):
        end = self.right - font.width(number, size)
        dot = font.width("·", size)
        count = int((end - x - 6)/dot) if dot > 0 else 0
        if count > 0:
            font.draw(self.page, x+3, baseline, "·"*count, size, (.64, .64, .64))
        font.draw(self.page, end, baseline, number, size, _INK)

    def prose(self, b, text, divider, *, failed=False):
        if self.columns == 2:
            size = max(8., min(9.5, round(b.font_size_pt*.91, 1)))
            style = _COMPACT_STYLES.get(b.kind) or _Style(size, 1.36, 0, 4.5)
        else:
            style = _STYLES.get(b.kind) or _Style(max(8.5, min(11., b.font_size_pt)), 1.45, 0, 6)
        size = style.size
        number = str(b.toc_page_num) if b.kind == "toc_entry" and b.toc_page_num else ""
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
        font = self.font(text)
        indent = 8 if b.kind == "caption" else 0
        hanging = reserved = 0.
        if b.kind == "toc_entry":
            reserved = font.width(number, size) + 12 if number else 0
            levels, step = (3, 10.) if self.columns == 2 else (4, 14.)
            indent = min(max(b.toc_indent_level, 0), levels)*step
            indent = min(indent, max(0., self.width-reserved-3*size))
            hanging = min(12., max(0., self.width-reserved-indent-2*size))
        padding = 4 if failed else 0
        width = self.width - indent - reserved - 2*padding
        lines = list(_wrap(font, size, b.inline_maths, width, hanging))
        if not lines:
            return

        gap = 7 if divider else style.before
        keep = min(self.bottom-self.top, gap + 3*size*style.leading)
        if b.kind == "heading" and self.y > self.top and self.bottom-self.y < keep:
            self.advance(keep)

        # Track one rectangle per physical segment, never a union spanning a
        # gutter or a page boundary. Keep space for the font's actual ink too.
        start = None
        segment = []

        def finish():
            if failed:
                self.failure_frame(b, fitz.Rect(self.left, start, self.right, self.y))
            elif b.kind == "caption":
                self.page.draw_line((self.left+1, start), (self.left+1, self.y),
                                    color=(.35, .48, .62), width=2)
            self.record(b, (self.left, start, self.right, self.y), "".join(segment), size)

        for i, line in enumerate(lines):
            advance = max(size*style.leading, line.ascent+line.descent+.05)
            if self.y+gap+(15 if failed and start is None else 0)+advance > self.bottom:
                if start is not None:
                    finish()
                    start, segment = None, []
                self.advance(gap + (15 if failed else 0) + advance)
            if start is None:
                if divider and i == 0:
                    self.page.draw_line((self.left, self.y+2), (self.left+self.width*.32, self.y+2),
                                        color=(.7, .7, .7), width=.4)
                self.y += gap
                start = self.y
                if failed:
                    self.y += 15
                gap = 0
            x = self.left + padding + indent + (hanging if i else 0)
            baseline = self.y + line.ascent
            line.paint(self.page, x, baseline, font, style)
            segment.extend(run.text for run in line.runs)
            if number and i == len(lines)-1:
                self.toc_number(font, number, size, x+line.width, baseline)
            self.y += advance
        finish()
        self.y += style.after

    def flow(self, blocks):
        previous = ""
        for b in blocks:
            self.checkpoint()
            if (b.kind in _PLATES or b.evidence.get("preservation_reason") == "non_horizontal"
                    or (b.preserved and not b.source_text.strip())
                    or (b.kind == "reference_block" and (b.crop_png or not b.source_text))):
                self.plate(b)
            elif b.preserved or b.kind == "reference_block":
                self.prose(b, b.source_text, False)
            elif not b.translated_text.strip():
                self.plate(b, failed=True)
            else:
                self.prose(b, b.translated_text, b.kind == "footnote" and previous != "footnote")
            previous = b.kind

    def band_type(self, block):
        if self.columns == 1 or block.column_index not in (0, 1):
            return "spanning"
        if block.kind in _PLATES and fitz.Rect(block.box).width > self.ir.width*.56:
            return "spanning"
        return "two_col"

    def compose(self):
        body = (block for block in self.ir.blocks if block.kind != "header_footer")
        for kind, group in groupby(body, self.band_type):
            blocks = list(group)
            self.bands.append(kind)
            start_page, start_y = self.page.number, self.y
            self.band_top = self.left_end = start_y
            toc = blocks[1:] if blocks[0].kind == "heading" else blocks
            self.continuous = kind == "two_col" and (
                not self.source_columns or all(block.column_index == 0 for block in blocks)
                or (bool(toc) and all(block.kind == "toc_entry" for block in toc)))
            if kind == "spanning" or self.continuous:
                self.position(start_page, 0 if self.continuous else -1, start_y)
                self.flow(blocks)
                self.y = max(self.y, self.left_end)
            else:
                ends = []
                for column in (0, 1):
                    self.position(start_page, column, start_y)
                    self.flow(block for block in blocks if block.column_index == column)
                    ends.append((self.page.number, self.y))
                last_page, bottom = max(ends)
                self.position(last_page, -1, bottom)


def render_scan_page_reflow(source_page, page_ir: ScanPageIR, *, target: str = "zh",
                            chinese_font: str = "", latin_font: str = "", font_resolver=None,
                            columns: int | None = None, control=None) -> tuple[fitz.Document, list[dict], dict]:
    """Return an owned, open fragment ready for document_pdf.append_bilingual."""
    if columns not in (None, 1, 2):
        raise ValueError("columns must be 1 or 2")
    resolver = font_resolver or graphic_font_resolver(chinese_font, latin_font)
    doc = fitz.open()
    try:
        panel = _Panel(doc, source_page, page_ir, columns, target, resolver, control)
        panel.compose()
        meta = dict(page_number=page_ir.page_number, page_count=len(doc), columns=panel.columns, bands=panel.bands,
                    warnings=panel.warnings, diagnostics=page_ir.diagnostics)
        return doc, panel.placed, meta
    except BaseException:
        doc.close()
        raise


def translate_and_render_scan_ir(source_page, page_ir, translator, emit=None, *, target="zh",
                                 chinese_font="", latin_font="", font_resolver=None, columns: int | None = None):
    translated, retained = translate_scan_ir(page_ir, translator, emit)
    doc, placed, meta = render_scan_page_reflow(
        source_page, translated, target=target, chinese_font=chinese_font, latin_font=latin_font,
        font_resolver=font_resolver, columns=columns, control=getattr(translator, "control", None))
    return doc, retained, placed, meta


def translate_scan_page_reflow(source, number, kind, analyzer, digest, translator, emit, *,
                               perception=None, reference_boxes=(), columns: int | None = None):
    """Use ScanAnalyzer's exact versioned cache and cold OCR path, before legacy grouping."""
    from .document_scan_perception import LocalOnnxPerception

    page = source[number]
    # regions() delegates both hits and fresh predictions to build(). Intercept
    # that seam on a private copy so concurrent users retain the normal builder.
    inputs = copy(analyzer)
    inputs.emit = getattr(analyzer, "emit", None) or emit or (lambda event: None)
    owner = getattr(analyzer, "translator", translator)
    if getattr(owner, "control", None) is None:
        # ScanAnalyzer's cache and pause-aware clock predate simple translators.
        inputs.translator = SimpleNamespace(store=getattr(owner, "store", None), control=JobControl())
    inputs.build = lambda page, kind, lines, areas, digest: (lines, areas)
    backend = perception or LocalOnnxPerception()
    # 相邻扫描页共用同一次识别结果；自带区域的分析器不参与跨页衔接。
    linked = getattr(analyzer, "linked_pages", None) if "regions" not in vars(analyzer) else None
    seen = getattr(analyzer, "page_irs", None) if linked else None

    def observe(index):
        if seen is not None and index in seen:
            return seen[index]
        found = inputs.regions(source[index], kind if index == number else linked[index][0], digest)
        if getattr(inputs, "model", None) is not None:
            analyzer.model = inputs.model
        if isinstance(found, tuple):
            boxes = reference_boxes if index == number else linked[index][1]
            ir = join_within_page(backend.extract_page(source[index], *found, page_number=index, reference_boxes=boxes))
            found = replace(ir, blocks=list(ir.blocks))
        if seen is not None:
            seen[index] = found
        return found

    def neighbour(index):
        if not linked or index not in linked:
            return None
        try:
            found = observe(index)
        except Cancelled:
            raise
        except Exception:
            return None  # 轮到该页时会照常报告失败原因
        return found if isinstance(found, ScanPageIR) else None

    data = observe(number)
    if isinstance(data, ScanPageIR):
        borrowed = getattr(analyzer, "borrowed_pages", ())
        ir = join_across_pages(neighbour(number-1), data, neighbour(number+1),
                               borrow_before=number-1 in borrowed, borrow_after=number+1 in borrowed)
        for old in [index for index in seen or () if index < number]:
            del seen[old]
        if ir.blocks:
            job = getattr(translator, "job", None)
            return translate_and_render_scan_ir(
                page, ir, translator, emit, target=getattr(job, "target", "zh"),
                chinese_font=getattr(job, "chinese_font", ""), latin_font=getattr(job, "latin_font", ""),
                columns=columns)
    # Rotated / shifted pages are rejected by ScanAnalyzer before build().
    reason = data[0]["reason"] if isinstance(data, list) and data else "扫描页未取得可定位内容，保留整页原图"
    doc = fitz.open()
    try:
        doc.insert_pdf(source, from_page=number, to_page=number)
    except BaseException:
        doc.close()
        raise
    issue = dict(id=f"P{number+1}", status="untranslated", coordinates="top-left", box=list(page.rect), reason=reason,
                 block_id=f"P{number+1}")
    return doc, [issue], [], dict(page_number=number, page_count=1, columns=columns or 1, bands=[], warnings=[reason])
