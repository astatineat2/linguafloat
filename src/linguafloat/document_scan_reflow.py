"""Translate the scan IR and flow it into independent, paper-sized reading panels."""
from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import copy
from dataclasses import dataclass, replace
import re
from types import SimpleNamespace
import unicodedata

import pymupdf as fitz

from .document_core import Cancelled, DocumentError, JobControl
from .document_fonts import FontPolicyError
from .document_graphic_layout import GraphicFontMetrics
from .document_graphics import graphic_font_resolver
from .document_scan_ir import InlineMathCrop, ScanBlock, ScanPageIR, render_opaque_crop
from .document_scan_layout import _describe_numeric_mismatch, _normalize_scan_glyphs, validate_scan_values


_MATH_TOKEN_RE = re.compile(r"\[MATH_\d{3,}\]")
_BROKEN_MATH = re.compile(
    r"(?:[\[［【]\s*math(?=[\s_＿\d\-\]］】])\s*[_＿\- ]?\s*|math[_＿])[\w.]*[\]］】]?", re.I | re.ASCII)
_PLATES = {"figure", "table", "display_equation"}
_PROTECTED = _PLATES | {"reference_block", "header_footer"}
_NUMBER = re.compile(
    r"(?:\d+(?:\.\d+)?|(?=[MDCLXVI])M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3}))", re.I)
_ROMAN_CAPTION = re.compile(r"^\s*(?:fig(?:ure)?\.?|table)\s+([IVXLCDM]+)\b", re.I)


def validate_math_placeholders(source_text: str, translated_text: str,
                               inline_maths: Sequence[InlineMathCrop]) -> tuple[bool, str]:
    """IDs may move, but every occurrence must still have exactly one source crop."""
    expected = Counter(_MATH_TOKEN_RE.findall(source_text))
    registered = Counter(m.id for m in inline_maths)
    actual = Counter(_MATH_TOKEN_RE.findall(translated_text))
    errors = []
    for label, diff in (("原文未注册", expected - registered), ("原文缺失", registered - expected),
                        ("译文缺失", expected - actual), ("译文多出或重复", actual - expected)):
        if diff:
            errors.append(label + " " + "、".join(diff.elements()))
    for label, text in (("原文", source_text), ("译文", translated_text)):
        broken = _BROKEN_MATH.findall(_MATH_TOKEN_RE.sub(" ", text))
        if broken:
            errors.append(label + "占位符格式错误 " + "、".join(broken))
    return not errors, "；".join(errors)


class _Rejected(DocumentError):
    """Only a rejected candidate merits a constrained second request."""


def _validate(block, value):
    if not isinstance(value, str) or not value.strip():
        raise _Rejected("译文为空，请完整翻译。")
    ok, diff = validate_math_placeholders(block.source_text, value, block.inline_maths)
    if not ok:
        raise _Rejected(f"公式占位符校验失败，{diff}。仅使用原有标记，每个按原文次数保留。")
    # IDs are opaque. In particular, 001 must never count as a measurement of 1.
    before = _MATH_TOKEN_RE.sub(" ", block.source_text)
    after = _MATH_TOKEN_RE.sub(" ", value)
    try:
        review = validate_scan_values(before, after)
    except DocumentError as exc:
        detail = _describe_numeric_mismatch(before, after) or str(exc)
        raise _Rejected(f"数值校验失败，{detail}。请逐项保留数值、单位、界限及对应对象。") from exc
    # Roman caption numbers are invisible to the decimal quantity checker.
    if block.kind == "caption" and (match := _ROMAN_CAPTION.match(before)):
        if not re.search(rf"(?<![A-Za-z]){match[1]}(?![A-Za-z])", after, re.I):
            raise _Rejected(f"请保留图表编号 {match[1]}。")
    return review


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
            block.translated_text = value.strip()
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
            text = _normalize_scan_glyphs(text, builtin)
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
_TOKENS = re.compile(_MATH_TOKEN_RE.pattern + r"|\n|[^\S\n]+|[A-Za-z0-9_]+(?:[.,'/+-][A-Za-z0-9_]+)*|.")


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
        ascent, descent = .82*size, .24*size
        for run in runs:
            ascent = max(ascent, run.height - run.offset)
            descent = max(descent, run.offset)
        line = _Line(runs, used, ascent, descent)
        runs, used, limit = [], 0., width - hanging
        return line

    for match in _TOKENS.finditer(font.text):
        token = match[0]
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
    gutter = 18.

    def __init__(self, doc, source, ir, columns, target, resolver, control):
        self.doc, self.source, self.ir = doc, source, ir
        self.columns, self.control = columns, control
        self.margin = max(28., ir.width*.055)
        self.bottom = ir.height - 30
        self.width = (ir.width - 2*self.margin - (columns-1)*self.gutter)/columns
        if self.width < 40 or self.bottom-self.top < 32:
            raise ValueError("扫描页需要足够的可打印空间和一栏或两栏布局")
        self.builtin = fitz.Font({"ja": "japan", "ko": "korea"}.get(target, "china-s"))
        self.resolver = resolver
        self.placed, self.warnings = [], []
        self.headers = [b for b in ir.blocks if b.kind == "header_footer"]
        self.column = columns-1
        self.advance()

    def font(self, text):
        return _Font(self.builtin, self.resolver, text, self.warnings)

    def checkpoint(self):
        if self.control is not None:
            self.control.checkpoint()

    def advance(self):
        self.checkpoint()
        self.column = (self.column+1) % self.columns
        self.left = self.margin + self.column*(self.width+self.gutter)
        self.right = self.left + self.width
        self.y = self.top
        if not self.column:
            self.page = self.doc.new_page(width=self.ir.width, height=self.ir.height)
            self.page.draw_rect(self.page.rect, color=None, fill=(1, 1, 1))
            self.header()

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
        scale = min(1.15, (self.width-2*padding)/box.width,
                    min(available*.78, available-label-2*padding)/box.height)
        w, h = box.width*scale, box.height*scale
        height = h + label + 2*padding
        if self.y + height > self.bottom:
            self.advance()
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
        style = _STYLES.get(b.kind) or _Style(max(8.5, min(11., b.font_size_pt)), 1.45, 0, 6)
        size = style.size
        number = str(b.toc_page_num) if b.kind == "toc_entry" and b.toc_page_num else ""
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
        font = self.font(text)
        indent = 8 if b.kind == "caption" else 0
        hanging = reserved = 0.
        if b.kind == "toc_entry":
            reserved = font.width(number, size) + 12 if number else 0
            indent = min(max(b.toc_indent_level, 0), 4)*14.
            indent = min(indent, max(0., self.width-reserved-3*size))
            hanging = min(12., max(0., self.width-reserved-indent-2*size))
        padding = 4 if failed else 0
        width = self.width - indent - reserved - 2*padding
        lines = list(_wrap(font, size, b.inline_maths, width, hanging))
        if not lines:
            return

        gap = 7 if divider else style.before
        if b.kind == "heading" and self.y > self.top and self.bottom-self.y < gap + 3*size*style.leading:
            self.advance()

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
            advance = max(size*style.leading, line.ascent+line.descent + .26*size)
            label = 15 if failed and start is None else 0
            if self.y+gap+label+advance > self.bottom:
                if start is not None:
                    finish()
                    start, segment = None, []
                self.advance()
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

    def compose(self):
        previous = ""
        for b in self.ir.blocks:
            self.checkpoint()
            if b.kind == "header_footer":
                continue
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


def render_scan_page_reflow(source_page, page_ir: ScanPageIR, *, target: str = "zh",
                            chinese_font: str = "", latin_font: str = "", font_resolver=None,
                            columns: int = 1, control=None) -> tuple[fitz.Document, list[dict], dict]:
    """Return an owned, open fragment ready for document_pdf.append_bilingual."""
    if columns not in (1, 2):
        raise ValueError("columns must be 1 or 2")
    resolver = font_resolver or graphic_font_resolver(chinese_font, latin_font)
    doc = fitz.open()
    try:
        panel = _Panel(doc, source_page, page_ir, columns, target, resolver, control)
        panel.compose()
        meta = dict(page_number=page_ir.page_number, page_count=len(doc), columns=columns,
                    warnings=panel.warnings, diagnostics=page_ir.diagnostics)
        return doc, panel.placed, meta
    except BaseException:
        doc.close()
        raise


def translate_and_render_scan_ir(source_page, page_ir, translator, emit=None, *, target="zh",
                                 chinese_font="", latin_font="", font_resolver=None, columns=1):
    translated, retained = translate_scan_ir(page_ir, translator, emit)
    doc, placed, meta = render_scan_page_reflow(
        source_page, translated, target=target, chinese_font=chinese_font, latin_font=latin_font,
        font_resolver=font_resolver, columns=columns, control=getattr(translator, "control", None))
    return doc, retained, placed, meta


def translate_scan_page_reflow(source, number, kind, analyzer, digest, translator, emit, *,
                               perception=None, reference_boxes=(), columns=1):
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
    data = inputs.regions(page, kind, digest)
    if getattr(inputs, "model", None) is not None:
        analyzer.model = inputs.model
    if isinstance(data, tuple):
        backend = perception or LocalOnnxPerception()
        ir = backend.extract_page(page, *data, page_number=number, reference_boxes=reference_boxes)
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
    return doc, [issue], [], dict(page_number=number, page_count=1, columns=columns, warnings=[reason])
