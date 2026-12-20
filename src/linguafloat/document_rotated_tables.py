"""Clean upright rendering and caption translation for rotated full-page table sheets.

BabelDOC 0.6.4 operates in unrotated mediabox space on /Rotate 90/270 pages, which
mangles landscape table captions and triggers spurious layout-failure red boxes on
vertical margin headers/footers. When an uncropped rotated page is dominated by a
protected table (translate_tables=False), keep the native upright page intact,
preserve its URI links in display coordinates, and translate its horizontal
landscape captions directly in display coordinates.
"""
from __future__ import annotations

import logging
import re
from statistics import median

import pymupdf as fitz

from linguafloat.document_core import Cancelled, DocumentError

logger = logging.getLogger(__name__)


def _normalize_span_text(text: str, font_name: str = "") -> str:
    """Repair private-encoding math symbol glyphs only for known publisher symbol fonts."""
    text = text.replace("\x01", "±").replace("\x04", "*")
    if re.search(r"AdvP|AdvOT|AdvTT|AdvMath|Symbol", font_name or "", re.I):
        text = text.replace("¼", "=").replace("þ", "+")
    return text


def _refine_table_top(page: fitz.Page, table_box: fitz.Rect) -> fitz.Rect:
    """Snap table_box.y0 down to the topmost wide horizontal table rule when DocLayout bled into a caption."""
    refined = fitz.Rect(table_box)
    min_width = max(120.0, refined.width * 0.60)
    wide_rules = []
    for d in page.get_drawings():
        r = fitz.Rect(d["rect"])
        if r.width >= min_width and r.height <= 2.5 and r.x0 <= refined.x0 + 25.0 and r.x1 >= refined.x1 - 25.0:
            wide_rules.append(r.y0)
    # If a wide table top rule already sits cleanly above refined.y0 (within 25pt),
    # do NOT snap downward past it onto a column-header separator line.
    if any(refined.y0 - 25.0 <= ry < refined.y0 - 4.0 for ry in wide_rules):
        return refined
    candidates = [ry for ry in wide_rules if refined.y0 - 4.0 <= ry <= refined.y0 + 35.0]
    if candidates:
        top_rule = min(candidates)
        if top_rule > refined.y0 + 2.0:
            refined.y0 = top_rule
    return refined


def _upright_outside_blocks(page: fitz.Page, table_box: fitz.Rect):
    """Group horizontal display-space text lines outside table_box into contiguous blocks."""
    table_box = _refine_table_top(page, table_box)
    raw_lines = []
    margin_rects = []
    for block in page.get_text("dict", flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            txt = "".join(_normalize_span_text(s["text"], s.get("font", "")) for s in line["spans"]).strip()
            if not txt:
                continue
            box = fitz.Rect(line["bbox"]) & page.rect
            if box.is_empty:
                continue
            if line["dir"] != (1, 0):
                margin_rects.append(box)
                continue
            cy = (box.y0 + box.y1) / 2
            if table_box.y0 + 1.5 <= cy <= table_box.y1 - 1.5 and table_box.x0 - 2 <= box.x1 and box.x0 <= table_box.x1 + 2:
                continue
            sizes = [s["size"] for s in line["spans"] if s["text"].strip()]
            raw_lines.append((box, txt, median(sizes) if sizes else 9.0))
    if not raw_lines:
        return [], margin_rects

    # Cluster word-level lines sharing the same visual baseline into visual rows.
    raw_lines.sort(key=lambda item: (round(item[0].y0, 1), item[0].x0))
    visual_rows = []
    for box, txt, size in raw_lines:
        if visual_rows:
            prev_box, prev_items, prev_size = visual_rows[-1]
            if abs(box.y0 - prev_box.y0) <= max(box.height, prev_box.height) * 0.45:
                prev_items.append((box, txt, size))
                visual_rows[-1] = (prev_box | box, prev_items, prev_size)
                continue
        visual_rows.append((fitz.Rect(box), [(box, txt, size)], size))

    rows = []
    for rbox, items, _ in visual_rows:
        items.sort(key=lambda it: it[0].x0)
        row_text = re.sub(r"\s+", " ", " ".join(it[1] for it in items)).strip()
        row_size = median(it[2] for it in items)
        rows.append((rbox, row_text, row_size))

    # Merge vertically adjacent visual rows on the same side (above or below table).
    rows.sort(key=lambda r: r[0].y0)
    blocks = []
    for rbox, rtxt, rsize in rows:
        side = "above" if rbox.y1 <= table_box.y0 + 3.0 else ("below" if rbox.y0 >= table_box.y1 - 3.0 else "other")
        if blocks and blocks[-1]["side"] == side and (rbox.y0 - blocks[-1]["box"].y1) <= max(rsize, blocks[-1]["size"]) * 0.9:
            blocks[-1]["box"] |= rbox
            blocks[-1]["lines"].append(rtxt)
        else:
            blocks.append(dict(side=side, box=fitz.Rect(rbox), lines=[rtxt], size=rsize))
    for blk in blocks:
        blk["text"] = re.sub(r"\s+", " ", " ".join(blk["lines"])).strip()
    return blocks, margin_rects


def _table_rects(page_rect: fitz.Rect, graphic_areas: list[dict]) -> list[fitz.Rect]:
    rects = [
        fitz.Rect(a["box"]) & page_rect
        for a in graphic_areas
        if a.get("kind") == "table" and a.get("box")
    ]
    return [r for r in rects if not r.is_empty]


def is_rotated_fullpage_table(
    source_page: fitz.Page,
    graphic_areas: list[dict],
    *,
    translate_tables: bool = False,
    translate_figures: bool = False,
) -> bool:
    """Return True when an uncropped /Rotate 90/270 page is dominated by a protected table."""
    if translate_tables or source_page.rotation not in (90, 270) or not graphic_areas:
        return False
    # Cropped rotated pages lose their cropbox on remove_rotation(), causing rect
    # mismatch in downstream graphics workflows and coordinate shifts.
    if source_page.cropbox != source_page.mediabox:
        return False
    # Never hijack a page containing figures that the user asked to translate.
    if translate_figures and any(a.get("kind") == "figure" for a in graphic_areas):
        return False
    page_area = source_page.rect.get_area()
    if page_area <= 0:
        return False
    table_rects = _table_rects(source_page.rect, graphic_areas)
    if not table_rects:
        return False
    union_rect = fitz.Rect(table_rects[0])
    for r in table_rects[1:]:
        union_rect |= r
    if union_rect.get_area() / page_area < 0.45:
        return False
    # Verify that outside-table horizontal text is compact (captions/notes, not full body prose).
    with fitz.open() as tmp:
        tmp.insert_pdf(source_page.parent, from_page=source_page.number, to_page=source_page.number,
                       links=False, annots=False)
        tmp[0].remove_rotation()
        blocks, _ = _upright_outside_blocks(tmp[0], union_rect)
    outside_chars = sum(len(b["text"]) for b in blocks if b["side"] == "other")
    if outside_chars > 120:
        return False
    caption_chars = sum(len(b["text"]) for b in blocks)
    return caption_chars <= 1500


def _render_caption_overlay(page_rect: fitz.Rect, draw_rect: fitz.Rect, text: str, orig_size: float,
                            target: str, font_pair: tuple[str, str]):
    """Render wrapped caption text cleanly inside draw_rect, returning PDF bytes or None."""
    font = fitz.Font({"ja": "japan", "ko": "korea"}.get(target, "china-s"))
    resolver = None
    if font_pair and font_pair[0]:
        from linguafloat.document_fonts import FitzFontResolver
        resolver = FitzFontResolver(*font_pair)

    def width(s: str, fs: float) -> float:
        return (sum(face.text_length(run, fontsize=fs) for run, face in resolver.runs(s))
                if resolver else font.text_length(s, fontsize=fs))

    def draw(p: fitz.Page, origin: tuple[float, float], s: str, fs: float):
        if resolver:
            resolver.draw_line(p, origin, s, fontsize=fs)
        else:
            p.insert_text(origin, s, fontname="LFRotCap", fontsize=fs)

    clean = re.sub(r"\s+", " ", text).strip()
    if not clean:
        return None
    orig_size = max(6.0, float(orig_size or 9.0))
    tokens = re.findall(r"[\u3400-\u9fff\u3000-\u303f\uff00-\uffef]\s*|[^\s\u3400-\u9fff\u3000-\u303f\uff00-\uffef]+\s*", clean)
    min_fs = max(6.0, orig_size * 0.78)
    scales = [1.0, 0.95, 0.9, 0.85, 0.8, min_fs / orig_size]
    seen_fs = set()
    for scale in scales:
        fs = round(max(min_fs, orig_size * scale), 2)
        if fs in seen_fs:
            continue
        seen_fs.add(fs)
        for spacing in (1.22, 1.15, 1.08):
            rows = []
            row = ""
            for tok in tokens:
                if row and width(row + tok, fs) > draw_rect.width:
                    rows.append(row.strip())
                    row = tok.lstrip()
                else:
                    row += tok
            if row.strip():
                rows.append(row.strip())
            if any(width(r, fs) > draw_rect.width + 0.5 for r in rows):
                continue
            total_h = fs + max(0, len(rows) - 1) * fs * spacing
            if total_h > draw_rect.height + 1.0:
                continue
            with fitz.open() as overlay:
                p = overlay.new_page(width=page_rect.width, height=page_rect.height)
                if not resolver:
                    p.insert_font(fontname="LFRotCap", fontbuffer=font.buffer)
                y = draw_rect.y0 + fs * 0.92
                for r in rows:
                    draw(p, (draw_rect.x0, y), r, fs)
                    y += fs * spacing
                overlay.subset_fonts()
                return overlay.tobytes()
    return None


def _restore_upright_uri_links(source_page: fitz.Page, target_page: fitz.Page, replaced_rects: list[fitz.Rect]) -> int:
    """Copy native URI links from a rotated source page into upright display coordinates."""
    if source_page.rect != target_page.rect:
        return 0
    added = 0
    for link in source_page.get_links():
        uri = link.get("uri", "")
        if link.get("kind") != fitz.LINK_URI or not re.match(r"^(?:https?://\S+|mailto:[^\s@]+@\S+)$", uri, re.I):
            continue
        box = fitz.Rect(link["from"]) & target_page.rect
        if box.is_empty:
            continue
        if any(box.intersects(r) for r in replaced_rects):
            continue
        target_page.insert_link({"kind": fitz.LINK_URI, "from": box, "uri": uri})
        added += 1
    if added:
        fitz.JM_refresh_links(target_page._pdf_page())
    return added


def build_rotated_table_page(source: fitz.Document, number: int, graphic_areas: list[dict],
                             translator, job, *, warnings: list[str] | None = None) -> fitz.Document:
    """Create a clean upright 1-page document for a rotated full-page table with translated captions."""
    fragment = fitz.open()
    try:
        # Never pass links=True across remove_rotation(): PyMuPDF warps rotated link
        # rectangles off-page. Re-attach verified URI links from source[number].get_links()
        # in upright display coordinates after remove_rotation().
        fragment.insert_pdf(source, from_page=number, to_page=number, links=False, annots=False)
        page = fragment[0]
        if page.rotation:
            page.remove_rotation()
        source_page = source[number]
        table_rects = _table_rects(page.rect, graphic_areas)
        if not table_rects or translator is None:
            _restore_upright_uri_links(source_page, page, [])
            return fragment
        table_box = fitz.Rect(table_rects[0])
        for r in table_rects[1:]:
            table_box |= r
        table_box = _refine_table_top(page, table_box)

        blocks, margin_rects = _upright_outside_blocks(page, table_box)
        if not blocks:
            _restore_upright_uri_links(source_page, page, [])
            return fragment

        font_pair = (getattr(job, "chinese_font", ""), getattr(job, "latin_font", ""))
        target = getattr(job, "target", "zh-Hans")
        control = getattr(translator, "control", None)

        pending_overlays: list[tuple[fitz.Rect, bytes]] = []
        for blk in blocks:
            if control is not None:
                control.checkpoint()
            if blk["side"] not in ("above", "below"):
                continue
            text = blk["text"]
            if not re.search(r"[A-Za-z]{2,}", text):
                continue
            b = blk["box"]
            left_limit = max([20.0] + [m.x1 + 6.0 for m in margin_rects if m.x1 < b.x0 + 2.0])
            right_limit = min([page.rect.width - 20.0] + [m.x0 - 6.0 for m in margin_rects if m.x0 > b.x1 - 2.0])
            x0 = max(left_limit, b.x0)
            x1 = min(right_limit, max(b.x1, table_box.x1))
            if blk["side"] == "above":
                y0 = max(16.0, b.y0 - 1.0)
                y1 = min(table_box.y0 - 2.0, b.y1 + 4.0)
            else:
                y0 = max(table_box.y1 + 2.0, b.y0 - 1.0)
                y1 = min(page.rect.height - 14.0, b.y1 + 5.0)
            draw_rect = fitz.Rect(x0, y0, x1, y1) & page.rect
            if draw_rect.width < 30 or draw_rect.height < 8:
                continue

            context = (
                "Academic landscape table caption or continuation note. Translate faithfully and concisely "
                "into the target language. Preserve table numbers, technical abbreviations, and math symbols (=, +, *, ±)."
            )
            previous = getattr(translator, "location", "文档")
            translator.location = f"PDF 第 {number + 1} 页 · 旋转表注"
            try:
                translated = translator.translate_fragment(text, context, part="旋转表注")
            except Cancelled:
                raise
            except DocumentError as exc:
                logger.warning("Rotated table caption translation skipped on page %d: %s", number + 1, exc)
                if warnings is not None:
                    warnings.append(f"原始第 {number + 1} 页：旋转表注未译（保留原表注）：{str(exc).splitlines()[0]}")
                continue
            finally:
                translator.location = previous

            if not translated or not translated.strip():
                continue
            overlay_bytes = _render_caption_overlay(page.rect, draw_rect, translated, blk["size"], target, font_pair)
            if not overlay_bytes:
                if warnings is not None:
                    warnings.append(f"原始第 {number + 1} 页：旋转表注译文超出表注安全区，已保留清晰原表注。")
                continue
            redact_rect = (b + (-1.0, -1.0, 1.0, 1.0)) & page.rect
            pending_overlays.append((redact_rect, overlay_bytes))

        replaced_rects = [r for r, _ in pending_overlays]
        if pending_overlays:
            from linguafloat.document_clip import prepare_text_redaction
            prepare_text_redaction(page)
            for redact_rect, _ in pending_overlays:
                page.add_redact_annot(redact_rect, fill=(1, 1, 1), cross_out=False)
            page.apply_redactions(images=0, graphics=0, text=0)
            page = fragment.reload_page(page)
            for _, overlay_bytes in pending_overlays:
                with fitz.open(stream=overlay_bytes, filetype="pdf") as overlay:
                    page.show_pdf_page(page.rect, overlay, 0)

        _restore_upright_uri_links(source_page, page, replaced_rects)
        return fragment
    except BaseException:
        fragment.close()
        raise
