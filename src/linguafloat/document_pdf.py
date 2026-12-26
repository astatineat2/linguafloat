"""PDF reading/OCR output and a version-pinned BabelDOC layout adapter."""
from __future__ import annotations

import html
import io
import hashlib
import json
import os
import re
import shutil
import threading
from importlib.metadata import version
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

from linguafloat.document_core import DocumentError, selected_pages
from linguafloat.document_metrics import active_clock
from linguafloat.document_references import reference_after_end, reference_boxes, reference_page_only


def chunk_page_numbers(pages: list[int], *, chunk_size: int = 20, threshold: int = 30) -> list[list[int]]:
    """Split long PDF page lists into bounded chunks while keeping short docs single-pass."""
    if not pages or chunk_size <= 0 or len(pages) <= threshold:
        return [list(pages)]
    return [list(pages[i:i + chunk_size]) for i in range(0, len(pages), chunk_size)]


def merge_chunk_rendered_pdfs(
    source_path: Path,
    chunk_outputs: list[tuple[list[int], Path]],
    output_path: Path,
    continuation_indices: dict[int, list[int]],
    control=None,
) -> Path:
    """Merge per-chunk BabelDOC mono PDFs while preserving exact 0-based page numbers and remapping continuations."""
    import pymupdf as fitz

    owner_map: dict[int, int] = {}
    for chunk_idx, (chunk_pages, _) in enumerate(chunk_outputs):
        for page_no in chunk_pages:
            owner_map[page_no] = chunk_idx

    chunk_docs = [fitz.open(chunk_path) for _, chunk_path in chunk_outputs]
    try:
        with fitz.open(source_path) as source_doc, fitz.open() as merged:
            total = len(source_doc)
            for page_no in range(total):
                if control is not None:
                    control.checkpoint()
                owner = owner_map.get(page_no)
                if owner is not None:
                    merged.insert_pdf(chunk_docs[owner], from_page=page_no, to_page=page_no)
                else:
                    merged.insert_pdf(source_doc, from_page=page_no, to_page=page_no)

            for chunk_idx, (chunk_pages, _) in enumerate(chunk_outputs):
                src_chunk = chunk_docs[chunk_idx]
                for page_no in chunk_pages:
                    old_indices = continuation_indices.get(page_no)
                    if not old_indices:
                        continue
                    remapped: list[int] = []
                    for old_idx in old_indices:
                        if control is not None:
                            control.checkpoint()
                        new_idx = len(merged)
                        merged.insert_pdf(src_chunk, from_page=old_idx, to_page=old_idx)
                        remapped.append(new_idx)
                    continuation_indices[page_no] = remapped

            merged.save(str(output_path), garbage=1, deflate=True)
    finally:
        for doc in chunk_docs:
            doc.close()
    return output_path


def open_document(path):
    import pymupdf as fitz
    if Path(path).suffix.lower() == ".pdf":
        result = fitz.open(path)
        if result.needs_pass:
            result.close()
            raise DocumentError("PDF 已加密，请先在本地解除密码后再导入。")
        return result
    from PIL import Image, ImageOps, ImageSequence
    result = fitz.open()
    with Image.open(path) as source:
        for frame in ImageSequence.Iterator(source):
            image = ImageOps.exif_transpose(frame).convert("RGB")
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            width, height = image.size
            scale = min(1, 1600 / max(width, height))
            page = result.new_page(width=width * scale, height=height * scale)
            page.insert_image(page.rect, stream=buffer.getvalue())
    return result


class DocumentOcr:
    def __init__(self):
        self.engine = None
        self.emit = None

    def measure(self, name, started):
        import time
        if self.emit:
            self.emit({"type": "measurement", "name": name, "seconds": time.perf_counter() - started})

    def recognize(self, page, positioned=False, *, clip=None, scale=None, words=False, single_line=False):
        import time
        import numpy as np
        import pymupdf as fitz
        import rapidocr
        if self.engine is None:
            started = time.perf_counter()
            models = Path(rapidocr.__file__).parent / "models"
            paths = {"Det.model_path": models / "PP-OCRv6_det_small.onnx",
                     "Rec.model_path": models / "PP-OCRv6_rec_small.onnx",
                     "Cls.model_path": models / "ch_ppocr_mobile_v2.0_cls_mobile.onnx"}
            if not all(path.is_file() for path in paths.values()):
                raise DocumentError("文档 OCR 模型缺失，请使用完整便携版。")
            from linguafloat.document_ocr import DocumentRapidOCR
            self.engine = DocumentRapidOCR(params={
                **{key: str(path) for key, path in paths.items()},
                "Global.log_level": "error", "Global.max_side_len": 2400,
                "EngineConfig.onnxruntime.intra_op_num_threads": 2,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1})
            self.measure("OCR 模型初始化", started)
        started = time.perf_counter()
        area = fitz.Rect(clip) & page.rect if clip is not None else page.rect
        scale = min(scale or 2.5, 2400 / max(area.width, area.height))
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=area, colorspace=fitz.csRGB, alpha=False)
        image = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
        self.measure("OCR 页面栅格化", started)
        started = time.perf_counter()
        options = {"return_word_box": True} if words else {}
        if single_line:
            from types import SimpleNamespace
            from rapidocr.main import RapidOCRError
            self.engine.return_word_box = words
            rgb_input = image[:, :, ::-1].copy()
            try:
                recognition = self.engine.recognize_txt([rgb_input])
            except RapidOCRError as error:
                if str(error) != "The text recognize result is empty":
                    raise
                self.measure("OCR 文字识别", started)
                return [] if positioned else ""
            boxes = np.array([[[0, 0], [pix.width, 0], [pix.width, pix.height], [0, pix.height]]], dtype=np.float32)
            if recognition.txts and words:
                recognition.word_results = self.engine.calc_word_boxes([rgb_input], boxes, recognition)
            result = SimpleNamespace(txts=recognition.txts, scores=recognition.scores,
                                     boxes=boxes, word_results=recognition.word_results)
        else:
            # RapidOCR keeps per-call flags on the engine. Graphic ratio
            # probes use recognition without detection on this same instance.
            from linguafloat.document_ocr import DocumentRapidOCR
            if isinstance(self.engine, DocumentRapidOCR):
                result = self.engine(image[:, :, ::-1].copy(), use_det=True,
                                     use_cls=self.engine.cfg.Global.use_cls, use_rec=True,
                                     return_word_box=words)
            else:
                result = self.engine(image[:, :, ::-1].copy(), **options)
        self.measure("OCR 文字识别", started)
        if positioned:
            if not getattr(result, "txts", None):
                return []
            if (getattr(result, "boxes", None) is None or getattr(result, "scores", None) is None
                    or len(result.txts) != len(result.boxes) or len(result.txts) != len(result.scores)):
                raise DocumentError("[文档 OCR 数据不完整] 定位识别缺少文字框或置信度；未按无文字处理。")
            def coordinates(box):
                box = np.asarray(box)
                return [(float(box[:, 0].min()) + pix.x) / scale,
                        (float(box[:, 1].min()) + pix.y) / scale,
                        (float(box[:, 0].max()) + pix.x) / scale,
                        (float(box[:, 1].max()) + pix.y) / scale]
            lines = [dict(text=text, confidence=float(score), box=coordinates(box),
                         horizontal=bool(abs(float(box[0, 1] - box[1, 1])) <=
                                         max(2, abs(float(box[1, 0] - box[0, 0])) * .035)))
                    for text, score, box in zip(result.txts, result.scores, result.boxes) if text.strip()]
            if words:
                for line, word_line in zip(lines, getattr(result, "word_results", ()) or ()):
                    line["words"] = [dict(text=t, confidence=float(s), box=coordinates(b))
                                     for t, s, b in word_line if b is not None and t.strip()]
            return lines
        if result.txts is None:
            return ""
        return "\n".join(t for t in result.txts if t.strip())


def needs_page_ocr(page, text):
    if len(text) < 15:
        return True
    if len(text) >= 300:
        return False
    # A digital header/page number must not hide a mostly scanned page.
    import pymupdf as fitz
    area = page.rect.get_area()
    return any((fitz.Rect(item["bbox"]) & page.rect).get_area() > area * .6
               for item in page.get_image_info())


def has_scanned_text_layer(page):
    """Searchable scans have abundant invisible OCR text over a page-sized image."""
    import pymupdf as fitz
    area = page.rect.get_area()
    boxes = [fitz.Rect(item['bbox']) & page.rect for item in page.get_image_info()]
    if not area or not boxes:
        return False
    total = hidden = 0
    for span in page.get_texttrace():
        count = len(span.get("chars", ()))
        total += count
        if span.get("type") == 3 or span.get("opacity", 1) == 0:
            hidden += count
    if not total or hidden / total < .8:
        return False
    if any(box.get_area() > area * .6 for box in boxes):
        return True
    # Some scanners encode a sheet as full-width strips. Count their union,
    # not the sum: overprinted duplicates must not turn a figure into a scan.
    sheet = page.rect
    for across, along in ((0,1),(1,0)):
        strips = [b for b in boxes if b[across] <= sheet[across] + .1*(sheet[across+2]-sheet[across])
                  and b[across+2] >= sheet[across+2] - .1*(sheet[across+2]-sheet[across])]
        if len(strips) < 2:
            continue
        covered, end = 0., sheet[along]
        for start, stop in sorted((b[along], b[along+2]) for b in strips):
            covered += max(0., stop-max(start,end)); end=max(end,stop)
        common = min(b[across+2] for b in strips)-max(b[across] for b in strips)
        if covered*common > area*.6:
            return True
    return False


_PREPRINT_STAMP = re.compile(
    r'arXiv:\d{4}\.\d{4,5}(?:v\d+)?\s+\[[\w.-]+\]\s+\d{1,2}\s+[A-Za-z]{3}\s+\d{4}')


def reading_page_clip(page):
    """Separate an isolated vertical preprint stamp before words are sorted."""
    import pymupdf as fitz

    if page.rotation:
        return None, ''
    lines = [line for block in page.get_text('dict', flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)['blocks']
             for line in block.get('lines', ())]
    for line in lines:
        if line['dir'] not in ((0, -1), (0, 1)):
            continue
        text = ' '.join(''.join(span['text'] for span in line['spans']).split())
        if not _PREPRINT_STAMP.fullmatch(text):
            continue
        box = fitz.Rect(line['bbox'])
        clip = fitz.Rect(page.rect)
        if box.x1 <= clip.x0 + .08 * clip.width:
            clip.x0 = box.x1 + 1
        elif box.x0 >= clip.x1 - .08 * clip.width:
            clip.x1 = box.x0 - 1
        else:
            continue
        if all(clip.contains(other['bbox']) for other in lines if other is not line):
            return clip, text
    return None, ''


def render_text_pdf(text, path, page_number):
    import pymupdf as fitz
    blocks = "".join("<p>" + html.escape(line) + "</p>" for line in text.split("\n") if line.strip())
    story = fitz.Story(html=f"<html><body><header>Page {page_number}</header>{blocks}</body></html>",
                       user_css="body { font-family: sans-serif; font-size: 11pt; line-height: 1.5; }"
                                "header { color: #65717c; font-size: 9pt; } p { margin: 8pt 0; }")
    with fitz.DocumentWriter(str(path)) as writer:
        more = True
        count = 0
        while more:
            device = writer.begin_page(fitz.Rect(0, 0, 595, 842))
            more, filled = story.place(fitz.Rect(42, 42, 553, 800))
            story.draw(device)
            writer.end_page()
            count += 1
            if count > 500:
                raise DocumentError("单页译文过长，无法排版。")


def save_composed_pdf(document, target):
    """Collect grafted resources after all page copies, overlays and links exist."""
    from linguafloat.document_source_fidelity import repair_delta_copy_maps
    repair_delta_copy_maps(document)
    from linguafloat.document_outline_copy import repair_outline_copy
    repair_outline_copy(document)
    document.save(str(target), garbage=4, deflate=True)
    compact_composed_pdf(target)


def compact_composed_pdf(target):
    """Reduce lossless resources; retain the published bytes if verification fails."""
    import os
    import tempfile
    import pymupdf as fitz

    # Type0 overlays can reintroduce full CJK fonts after the engine subset.
    # Reopening also resolves duplicate references left by the first GC pass.
    with fitz.open(target) as baseline:
        if (baseline.is_form_pdf or baseline.get_ocgs() or baseline.is_encrypted
                or any(page.first_annot for page in baseline)):
            return
        big_font = any(baseline.xref_get_key(x, 'Length1')[0] == 'int' and
                       int(baseline.xref_get_key(x, 'Length1')[1]) > 2_000_000
                       for x in range(1, baseline.xref_length()))
        # After grafting, identical images may still have different indirect
        # colour-space or mask references at the first save. MuPDF checks the
        # complete objects, not just compressed pixels, on the second pass.
        image_refs = {row[0] for page in baseline for row in page.get_images()}
        if not big_font and len(image_refs) < 2:
            return
    fd, candidate = tempfile.mkstemp(dir=Path(target).parent, suffix='.pdf')
    os.close(fd)
    merged = Path(candidate).with_suffix('.merged.pdf')
    try:
        with fitz.open(target) as compact:
            if big_font:
                compact.subset_fonts()
            compact.save(candidate, garbage=4, deflate=True)
        # A pass can first coalesce indirect dependencies, leaving equivalent
        # image dictionaries to be shared only on the next pass.
        if len(image_refs) > 1:
            with fitz.open(candidate) as compact:
                compact.save(merged, garbage=4, deflate=True)
            if merged.stat().st_size < os.path.getsize(candidate):
                os.replace(merged, candidate)
        if os.path.getsize(candidate) >= os.path.getsize(target):
            return
        with fitz.open(target) as before, fitz.open(candidate) as after:
            if len(before) != len(after) or before.get_toc() != after.get_toc():
                return
            def links(page):
                return [{k: v for k, v in link.items() if k not in {'xref', 'id'}} for link in page.get_links()]
            for a, b in zip(before, after, strict=True):
                if (links(a) != links(b) or a.get_text('words') != b.get_text('words') or
                        a.get_pixmap().samples != b.get_pixmap().samples):
                    return
        os.replace(candidate, target)
    except (RuntimeError, ValueError, OSError) as exc:
        import logging
        logging.getLogger(__name__).warning('Optional PDF compaction skipped: %s', exc)
    finally:
        Path(candidate).unlink(missing_ok=True)
        merged.unlink(missing_ok=True)


def append_bilingual(dual, source, number, fragment, arrangement):
    """A fragment belongs to exactly one source page, including its continuations."""
    import pymupdf as fitz
    from linguafloat.document_masthead import external_web_uri, printed_uri_buttons, restore_masthead_actions
    if arrangement == "alternating":
        start = len(dual)
        dual.insert_pdf(source, from_page=number, to_page=number)
        dual.insert_pdf(fragment)
        from linguafloat.document_panel_text import promote_verified_panel
        for offset in range(len(fragment)):
            promote_verified_panel(dual[start + 1 + offset])
        for index, page in enumerate((source[number], *fragment)):
            links = [dict(uri=uri, **{'from': link['from']}) for link in page.get_links()
                     if (uri := external_web_uri(page, link)) and uri.startswith('www.')]
            restore_masthead_actions(dual[start+index], links)
        return
    original = source[number]
    for index, translated_page in enumerate(fragment):
        left, right = original.rect, translated_page.rect
        height = max(left.height, right.height)
        gap, header = 20, 26
        sheet = dual.new_page(width=left.width + right.width + gap, height=height + header)
        sheet.insert_text((12, 17), f"Original {number + 1} | Translation {index + 1}/{len(fragment)}", fontsize=9)
        for document, page_no, rect in (
            (source, number, fitz.Rect(0, header, left.width, header + left.height)),
            (fragment, index, fitz.Rect(left.width + gap, header, sheet.rect.width, header + right.height)),
        ):
            # Blank pages have no content stream and cannot be shown with show_pdf_page.
            page = document[page_no]
            if page.get_contents():
                if page.rotation:
                    # PyMuPDF show_pdf_page ignores source /Rotate and clips rotated
                    # landscape pages to their unrotated mediabox. Bake rotation into
                    # a single-page copy so 90/180/270 panels render unclipped.
                    with fitz.open() as normalized:
                        normalized.insert_pdf(document, from_page=page_no, to_page=page_no, links=False, annots=False)
                        normalized[0].remove_rotation()
                        sheet.show_pdf_page(rect, normalized, 0)
                else:
                    sheet.show_pdf_page(rect, document, page_no)
            # show_pdf_page copies drawing operators, not link annotations.
            # These panels use the native page size; external destinations stay exact.
            links = page.get_links()
            for button in printed_uri_buttons(page):
                if not any(button['from'].intersects(link['from']) for link in links):
                    links.append(button)
            for link in links:
                if uri := external_web_uri(page, link):
                    # get_links() already returns rotated page coordinates.
                    box = fitz.Rect(link["from"])
                    box += (rect.x0, rect.y0, rect.x0, rect.y0)
                    sheet.insert_link({"kind": fitz.LINK_URI, "from": box, "uri": uri})


def restore_bilingual_source_links(dual, source, page_map, arrangement, control=None):
    """Resolve original-panel jumps only after all selected destinations exist."""
    import math
    from urllib.parse import parse_qs, urlsplit
    import pymupdf as fitz
    destinations = {item['source']: item['start'] for item in page_map}
    names = source.resolve_names()
    offset = fitz.Point(0, 0 if arrangement == 'alternating' else 26)
    restored = omitted = 0
    for item in page_map:
        if control:
            control.checkpoint()
        original = source[item['source']]
        zooms = {}
        current = original.first_link
        while current is not None:
            # PyMuPDF's dictionary reports zoom=0 even for explicit XYZ zooms;
            # its resolved destination URI retains the actual percentage.
            uri = current.uri or ''
            value = parse_qs(urlsplit(uri).fragment).get('zoom', ['0'])[0].split(',')[0] if uri.startswith('#') else '0'
            try:
                zoom = float(value) / 100
                if math.isfinite(zoom) and zoom >= 0:
                    zooms[current.xref] = zoom
            except ValueError:
                pass
            current = current.next
        copies = 1 if arrangement == 'alternating' else item['count']
        for index in range(copies):
            page = dual[item['start'] + index]
            panel = original.rect + (offset.x, offset.y, offset.x, offset.y)
            # Single-page insert_pdf can preserve self-links but drops jumps
            # elsewhere. Rebuild both together to avoid stale or duplicate IDs.
            for existing in page.get_links():
                if existing['kind'] in (fitz.LINK_GOTO, fitz.LINK_NAMED) and panel.contains(existing['from']):
                    page.delete_link(existing)
            for link in original.get_links():
                if link['kind'] not in (fitz.LINK_GOTO, fitz.LINK_NAMED):
                    continue
                target = link.get('page', -1)
                point = link.get('to')
                zoom = zooms.get(link['xref'], link.get('zoom', 0))
                viewport = None
                if link['kind'] == fitz.LINK_NAMED:
                    # Resolve in the source name tree, not the imported fragment.
                    # Reading the PDF string avoids mojibake in get_links names.
                    raw_type, name = source.xref_get_key(link['xref'], 'Dest')
                    if raw_type not in ('string', 'name'):
                        raw_type, name = source.xref_get_key(link['xref'], 'A/D')
                    entry = names.get(name) if raw_type in ('string', 'name') else None
                    if not entry or entry.get('page', -1) not in destinations:
                        omitted += 1
                        continue
                    target = entry['page']
                    transform = source[target].transformation_matrix * source[target].rotation_matrix
                    if 'to' in entry:
                        point = fitz.Point(entry['to']) * transform
                        zoom = entry.get('zoom', 0)
                    else:
                        parts = entry.get('dest', '').split()
                        try:
                            values = [float(value) for value in parts[1:]]
                        except ValueError:
                            values = []
                        if (parts[:1] != ['/FitR'] or len(values) != 4 or
                                not all(math.isfinite(value) for value in values)):
                            omitted += 1
                            continue
                        viewport = fitz.Rect(values) * transform
                        point = viewport.tl
                if target not in destinations or not isinstance(point, fitz.Point) or not all(
                        math.isfinite(value) for value in (*point, *link['from'])):
                    omitted += 1
                    continue
                box = fitz.Rect(link['from']) + (offset.x, offset.y, offset.x, offset.y)
                if box.is_empty or not panel.contains(box):
                    omitted += 1
                    continue
                destination = dual[destinations[target]]
                page.insert_link(dict(kind=fitz.LINK_GOTO, page=destinations[target], zoom=zoom,
                                      to=(point + offset) * destination.derotation_matrix,
                                      **{'from': box * page.derotation_matrix}))
                if viewport is not None:
                    target_box = (viewport + (offset.x, offset.y, offset.x, offset.y)) * (
                        destination.derotation_matrix * ~destination.transformation_matrix)
                    values = ' '.join(f'{value:.8g}' for value in target_box)
                    xref = page.annot_xrefs()[-1][0]
                    dual.xref_set_key(xref, 'A/D', f'[{destination.xref} 0 R /FitR {values}]')
                restored += 1
    return dict(restored=restored, omitted=omitted)


def check_layout_paragraph(paragraph, characters, page_number=None, *, floor_override=None):
    """Reject detectable lost text or excessive shrinking in the pinned engine."""
    if not (paragraph.unicode or "").strip():
        return
    scale = paragraph.scale if paragraph.scale is not None else 1
    original_size = getattr(paragraph.pdf_style, "font_size", None)
    import re
    snippet = re.sub(r"<[^>]+>", "", paragraph.unicode)
    snippet = " ".join(snippet.split())
    snippet = snippet[:100] + ("…" if len(snippet) > 100 else "")
    location = f"原始第 {page_number} 页" if page_number is not None else "原始页码暂无法定位"
    if not characters:
        raise DocumentError(f"[PDF 文字未绘制] {location}\n"
                            f"检查结果：该段有文字，但版式引擎未生成可绘制字符。\n译文片段：{snippet}\n"
                            "可能原因：文本框、字体或复杂格式处理异常；尚不能确认具体原因。\n"
                            "处理建议：保留版式模式未改变；检查该页字体、文本框及排版报告，可复用译文仅重新排版。\n"
                            "输出状态：未发布不完整结果，原文件未修改。")
    # Original small print may remain small; it cannot be shrunk further,
    # except compact CJK table cells explicitly authorized by LayoutPolicy.find.
    base_floor = floor_override if isinstance(floor_override, (int, float)) and 4.5 <= floor_override <= 6 else 6
    floor = min(original_size, base_floor) if original_size else base_floor
    if original_size and original_size * scale < floor - 1e-6:
        raise DocumentError(f"[PDF 字号过小] {location}\n"
                            f"检查结果：原段落字号 {original_size:.4f}pt，缩放系数 {scale:.4f}，"
                            f"排版后 {original_size * scale:.4f}pt，低于该段 {floor:g}pt 下限（正文最低 6pt；原有小字不再缩小）。\n译文片段：{snippet}\n"
                            "可能原因：文本框高度、行距、字体度量或译文长度共同影响；不代表中文一定比英文长。\n"
                            "处理建议：保留版式模式未改变；检查该页文本框及行距，可复用译文仅重新排版。\n"
                            "输出状态：未发布该次结果，原文件未修改。")


def translate_reading_pdf(job, translator, output, emit):
    import pymupdf as fitz
    from linguafloat.document_failures import diagnostic, mark_pdf
    retained = {}

    def retain(number, page, error, stage):
        retained[number] = [dict(diagnostic(error, stage), box=list(page.rect),
                                 status="untranslated", coordinates="top-left")]
    ocr = DocumentOcr()
    ocr.emit = emit
    warnings = ["阅读版重新排版，不复刻原文公式、图表及多栏布局；双语版保留原文页面。"]
    scanned = 0
    translated = 0
    store = getattr(translator, "store", None)
    with open(job.source, "rb") as handle:
        source_digest = hashlib.file_digest(handle, "sha256").hexdigest() if store else ""
    with open_document(job.source) as source, fitz.open() as mono, fitz.open() as dual:
        pages = selected_pages(job.pages, len(source), job.trial)
        boundary = job.reference_boundary if job.skip_references else {}
        texts = []
        after_texts, after_results, reading_stamps = {}, {}, {}
        for i, number in enumerate(pages):
            translator.location = f"PDF 第 {number + 1} 页"
            translator.control.checkpoint()
            if number in boundary.get("uncertain_pages", []):
                retain(number, source[number], DocumentError("参考文献与正文范围无法安全分离，保留本页原文"), "参考文献边界")
                texts.append("")
                continue
            if reference_page_only(boundary, number):
                texts.append("")
                continue
            page = source[number]
            cache_key = f"document-page-v1:pymupdf-{fitz.VersionBind}:rapidocr-{version('rapidocr')}:{source_digest}:{number}"
            clip, stamp = reading_page_clip(page)
            if clip is not None:
                cache_key += ':isolated-preprint-margin'
            cache_started = active_clock(translator.control)
            cached = store.get(cache_key) if store else None
            try:
                cached = json.loads(cached) if cached else None
                if not isinstance(cached, dict) or not isinstance(cached.get("text"), str) or type(cached.get("ocr")) is not bool:
                    cached = None
            except (ValueError, TypeError):
                cached = None
            emit({"type": "measurement", "name": "页面缓存查询及解码",
                  "seconds": active_clock(translator.control) - cache_started})
            emit({"type": "progress", "stage": "解析中", "stage_key": "reading-parse", "value": int(i * 10 / len(pages)), "message": f"读取第 {number + 1} 页"})
            started = active_clock(translator.control)
            text = cached["text"] if cached else page.get_text(sort=True, clip=clip).strip()
            used_ocr = cached["ocr"] if cached else needs_page_ocr(page, text)
            if not cached:
                emit({"type": "measurement", "name": "PDF 文本提取及页面分类",
                      "seconds": active_clock(translator.control) - started})
            if not cached and used_ocr:
                emit({"type": "progress", "stage": "OCR 中", "stage_key": f"ocr-{number}", "value": int(i * 10 / len(pages)), "message": f"本地 OCR：第 {number + 1} 页"})
                try:
                    text = ocr.recognize(page)
                except Exception as error:
                    retain(number, page, error, "OCR")
                    text = ""
            if used_ocr:
                scanned += 1
            elif stamp:
                reading_stamps[i] = stamp
            if store and not cached and text.strip():
                store.put(cache_key, json.dumps({"text": text, "ocr": used_ocr}, ensure_ascii=False))
            elif cached:
                emit({"type": "measurement", "name": "页面解析/OCR 缓存命中", "seconds": 0})
            protected = [fitz.Rect(b) for b in reference_boxes(boundary, number)]
            if protected and number not in retained:
                from linguafloat.document_references import _digital_lines
                try:
                    rows = ocr.recognize(page, positioned=True) if used_ocr else _digital_lines(page)
                    if i in reading_stamps:
                        rows = [row for row in rows if clip.contains(row['box'])]
                    crossing = [r for r in rows if any(fitz.Rect(r["box"]).intersects(b)
                                and not (b + (-2, -2, 2, 2)).contains(fitz.Rect(r["box"])) for b in protected)]
                    if crossing:
                        raise DocumentError("参考文献边界穿过提取行，阅读版保留该页原文")
                    if not rows:
                        raise DocumentError("参考文献页面未取得可定位文字，阅读版保留该页原文")
                except Exception as error:
                    retain(number, page, error, "参考文献边界")
                    text = ""
                else:
                    split = boundary.get("column_splits", {}).get(str(number))
                    ordered = [r for r in sorted(rows, key=lambda r: (
                               split is not None and r["box"][0] >= split, r["box"][1], r["box"][0]))
                               if not any(fitz.Rect(r["box"]).intersects(b) for b in protected)]
                    after = [r for r in ordered if reference_after_end(boundary, number, r["box"])]
                    after_texts[i] = "\n".join(r["text"] for r in after)
                    text = "\n".join(r["text"] for r in ordered if r not in after)
            translator.control.checkpoint()
            texts.append(text)
        results = [None] * len(texts)
        if hasattr(translator, "set_source_context"):
            from linguafloat.document_context import SourceBlock
            translator.set_source_context(SourceBlock(t, "page") for i, text in enumerate(texts)
                                          for t in (text, after_texts.get(i, "")) if t.strip())
        total_work = sum(len(t) for t in texts) + sum(len(t) for t in after_texts.values())
        done = 0
        def progress():
            emit({"type": "progress", "stage": "翻译中", "stage_key": "reading-translate",
                  "work_done": done, "work_total": total_work, "value": 10 + int(done * 70 / max(1, total_work)),
                  "message": f"已翻译 {done}/{total_work} 字符"})
        progress()
        def translate_page(index, after=False):
            translator.control.checkpoint()
            translator.location = f"PDF 第 {pages[index] + 1} 页"
            return translator.translate(after_texts[index] if after else texts[index])
        with ThreadPoolExecutor(max_workers=getattr(getattr(translator, "gate", None), "maximum", 1)) as pool:
            futures = {pool.submit(translate_page, i): (i, False) for i, text in enumerate(texts)
                       if text.strip()}
            futures.update({pool.submit(translate_page, i, True): (i, True) for i, text in after_texts.items() if text.strip()})
            try:
                for future in as_completed(futures):
                    translator.control.checkpoint()
                    i, after = futures[future]
                    try:
                        if after:
                            after_results[i] = future.result()
                        else:
                            results[i] = future.result()
                    except Exception as error:
                        retain(pages[i], source[pages[i]], error, "翻译")
                    done += len(after_texts[i] if after else texts[i])
                    translated += 1
                    progress()
            except BaseException:
                for future in futures:
                    future.cancel()
                raise
        reading_starts = []
        for i, (number, text) in enumerate(zip(pages, texts)):
            reading_starts.append((number, len(mono)))
            translator.control.checkpoint()
            if reference_page_only(boundary, number):
                with fitz.open() as fragment:
                    fragment.insert_pdf(source, from_page=number, to_page=number)
                    mono.insert_pdf(fragment)
                    if job.bilingual:
                        append_bilingual(dual, source, number, fragment, job.bilingual_layout)
                continue
            if reference_boxes(boundary, number) and not text.strip() and not after_texts.get(i) and number not in retained:
                with fitz.open() as fragment:
                    fragment.insert_pdf(source, from_page=number, to_page=number)
                    mono.insert_pdf(fragment)
                    if job.bilingual:
                        append_bilingual(dual, source, number, fragment, job.bilingual_layout)
                continue
            if not text.strip() and not after_texts.get(i):
                warnings.append(f"第 {number + 1} 页未识别到文字。")
                if number not in retained:
                    retain(number, source[number], DocumentError("未识别到文字"), "OCR/提取")
                result = ""
            else:
                result = results[i]
            rendered = output / "page.tmp.pdf"
            after_rendered = output / "after-references.tmp.pdf"
            emit({"type": "progress", "stage": "排版中", "stage_key": "reading-layout", "work_done": i, "work_total": len(pages), "value": 80 + int(i * 15 / len(pages)), "message": f"排版第 {number + 1} 页"})
            if number not in retained and text.strip():
                try:
                    if stamp := reading_stamps.get(i):
                        result = stamp + '\n' + result
                    render_text_pdf(result, rendered, number + 1)
                except Exception as error:
                    retain(number, source[number], error, "排版")
            if number not in retained and after_texts.get(i):
                try:
                    render_text_pdf(after_results[i], after_rendered, number + 1)
                except Exception as error:
                    retain(number, source[number], error, "附录排版")
            if number in retained:
                with fitz.open() as fragment:
                    fragment.insert_pdf(source, from_page=number, to_page=number)
                    mark_pdf(fragment[0], retained[number], number)
                    mono.insert_pdf(fragment)
                    if job.bilingual:
                        append_bilingual(dual, source, number, fragment, job.bilingual_layout)
                continue
            # Grafted PDF pages can retain their backing stream until dual closes.
            if text.strip():
                with fitz.open(stream=rendered.read_bytes(), filetype="pdf") as fragment:
                    mono.insert_pdf(fragment)
                    if job.bilingual:
                        append_bilingual(dual, source, number, fragment, job.bilingual_layout)
            if boxes := reference_boxes(boundary, number):
                # Reading mode has no fixed page geometry. Append the original
                # bibliography without copying hidden body text or dropping links.
                with fitz.open() as original:
                    tail = original.new_page(width=source[number].rect.width, height=source[number].rect.height)
                    if boundary.get('evidence') == 'cropped-terminal-numbered-columns':
                        from linguafloat.document_source_fidelity import restore_columns
                        restore_columns(tail, source[number], boxes)
                    else:
                        from linguafloat.document_references import retain_pdf_tail
                        retain_pdf_tail(tail, source[number], dict(boxes=boxes))
                    original.reload_page(tail)
                    mono.insert_pdf(original)
                    if job.bilingual:
                        if job.bilingual_layout == "alternating":
                            dual.insert_pdf(original)
                        else:
                            append_bilingual(dual, source, number, original, job.bilingual_layout)
            if after_texts.get(i):
                # Keep an appendix on the same source page after its retained bibliography.
                with fitz.open(stream=after_rendered.read_bytes(), filetype="pdf") as fragment:
                    mono.insert_pdf(fragment)
                    if job.bilingual:
                        append_bilingual(dual, source, number, fragment, job.bilingual_layout)
            rendered.unlink(missing_ok=True)
            after_rendered.unlink(missing_ok=True)
            emit({"type": "progress", "stage": "排版中", "stage_key": "reading-layout", "work_done": i + 1, "work_total": len(pages), "value": 80 + int((i + 1) * 15 / len(pages)), "message": f"已完成 {i + 1}/{len(pages)} 页（原文第 {number + 1} 页）"})
        if not translated and not boundary and not retained:
            raise DocumentError("所选页面未识别到可翻译文字，请检查图片清晰度或页码。")
        if not job.mono:
            save_composed_pdf(mono, output / 'export-panel.pdf')
        mapping = [dict(source=n,start=s,count=e-s) for (n,s),(_,e) in zip(reading_starts,reading_starts[1:]+[(0,len(mono))])]
        (output / 'export-pages.json').write_text(json.dumps(mapping),'utf8')
        outputs = []
        for enabled, label, document in ((job.mono, "译文", mono), (job.bilingual, "双语", dual)):
            if enabled:
                target = output / f"{Path(job.source).stem}.{label}.pdf"
                emit({"type": "progress", "stage": "保存中", "value": None, "message": f"保存{label}"})
                save_composed_pdf(document, target)
                outputs.append(str(target))
    if scanned:
        warnings.append(f"{scanned} 页使用了本地 OCR；复杂表格、公式和手写文字需人工核对。")
    if retained:
        (output / "layout-report.json").write_text(json.dumps(dict(mode="reading", untranslated_regions=retained),
            ensure_ascii=False, indent=2), encoding="utf-8")
    return outputs, warnings


def translate_layout_pdf(job, translator, output, emit):
    from linguafloat.document_scan_layout import classify_page, translate_mixed_layout_pdf
    with open_document(job.source) as document:
        pages = selected_pages(job.pages, len(document), job.trial)
        kinds = {p: classify_page(document[p]) for p in pages}
        scanned = [p for p in pages if kinds[p] not in {"digital", "empty"}
                   and not reference_page_only(job.reference_boundary if job.skip_references else {}, p)]
    if scanned:
        return translate_mixed_layout_pdf(job, translator, output, emit, pages, kinds)
    from babeldoc.babeldoc_exception.BabelDOCException import ScannedPDFError
    try:
        return _translate_layout_pdf(job, translator, output, emit)
    except ScannedPDFError as exc:
        raise DocumentError("[扫描类型判定不一致] 保留版式引擎检测到扫描内容，但页面预检未能安全定位扫描区域。\n"
                            f"原始页码：{', '.join(str(p + 1) for p in pages)}。\n"
                            "已停止本次输出，未切换阅读版；请按页试译以定位页面，已有译文缓存保留。") from exc


def _translate_layout_pdf(job, translator, output, emit, *, defer_graphics=False):
    import gc
    translator.location = "PDF 保留版式引擎（无法可靠定位原始页码）"
    # Upstream internal adapters are isolated in document_engine and verified before use.
    from linguafloat.document_engine import build_babeldoc_config, verify_babeldoc_contract
    babeldoc_version = verify_babeldoc_contract()
    from babeldoc.format.pdf import high_level as babel
    from babeldoc.progress_monitor import ProgressMonitor
    from babeldoc.format.pdf.document_il.backend.pdf_creater import PDFCreater
    from linguafloat.document_layout import LayoutPolicy

    with open_document(job.source) as document:
        all_pages = selected_pages(job.pages, len(document), job.trial)
        pages = [p for p in all_pages if not reference_page_only(job.reference_boundary if job.skip_references else {}, p)]
    if not pages:
        from linguafloat.document_postprocess import save_body_artifact
        checkpoint = (lambda body, mapping: save_body_artifact(output, job, body, mapping, translator)) if job.workflow == "body" else None
        return (assemble_layout_pdf(job, all_pages, job.source, output, {}, translator.control,
                                   body_checkpoint=checkpoint),
                ["所选页面均在已确认的参考文献范围内，保留原页，未请求翻译。"])
    started = active_clock(translator.control)
    policy = LayoutPolicy(translator.control, job.source, set(pages), translator=translator)
    if job.skip_references and job.reference_boundary:
        policy.reference_boundary = job.reference_boundary
        import pymupdf as fitz
        with open_document(job.source) as original:
            for number in job.reference_boundary.get("uncertain_pages", []):
                if number in pages:
                    policy.retained_regions[number].append(dict(box=list(original[number].rect),
                        coordinates="top-left", status="untranslated", stage="参考文献边界",
                        reason="参考文献与正文分栏无法安全分离，保留本页原文；未宣称精确识别"))
        for page_no, (height, entries) in list(policy.scientific.references.items()):
            boxes = [fitz.Rect(box) for box in reference_boxes(job.reference_boundary, page_no)]
            if reference_page_only(job.reference_boundary, page_no):
                policy.scientific.references[page_no] = (height, [])
            else:
                policy.scientific.references[page_no] = (height, [entry for entry in entries if not any(
                    fitz.Rect(entry["box"]).intersects(box) for box in boxes)])
    from linguafloat.document_graphics import DocumentEnhancer
    enhancer = DocumentEnhancer(translator,emit)
    policy.repair_source_digest = enhancer.digest
    graphic_key=""
    if enhancer.analyzer:
        from linguafloat.document_graphics import PROTECTION_SCHEMA
        graphic_key=f"-{PROTECTION_SCHEMA}-t{int(job.translate_tables or job.workflow == 'body')}-f{int(job.translate_figures)}"
        with open_document(job.source) as document:
            for number in pages:
                areas=enhancer.analyzer.protection_regions(document[number],enhancer.digest,
                                                           translate_tables=job.translate_tables or job.workflow == "body")
                from linguafloat.document_references import boundary_intersects
                from linguafloat.document_geometry import source_graphic_area
                enabled=[source_graphic_area(document[number],a) for a in areas if not boundary_intersects(
                    job.reference_boundary if job.skip_references else {}, number, a["box"])]
                policy.graphic_regions[number]=enabled
                for area in enabled:
                    region = dict(box=area['pdf_box'],kind="graphic_source",area_kind=area.get('kind'))
                    if area.get('evidence') == 'native-vertical-table-rules':
                        region['native_vertical_table'] = area
                    policy.retained_regions[number].append(region)
    enhancer.body_areas=policy.graphic_regions
    rotated_table_pages = {}
    if enhancer.analyzer and not job.translate_tables:
        from linguafloat.document_rotated_tables import is_rotated_fullpage_table
        from linguafloat.document_references import boundary_intersects
        uncertain_ref_pages = set((job.reference_boundary if job.skip_references else {}).get("uncertain_pages", ()))
        with open_document(job.source) as document:
            for number in pages:
                translator.control.checkpoint()
                if number in uncertain_ref_pages:
                    continue
                pg = document[number]
                if pg.rotation not in (90, 270):
                    continue
                areas = policy.graphic_regions.get(number, [])
                if not any(a.get("kind") == "table" for a in areas):
                    # Non-body workflows with translate_tables=False omit table regions from
                    # protection_regions; query table regions directly for rotated-sheet check.
                    discovered = enhancer.analyzer.protection_regions(pg, enhancer.digest, translate_tables=True)
                    areas = [
                        a for a in discovered
                        if not boundary_intersects(job.reference_boundary if job.skip_references else {}, number, a["box"])
                    ]
                if is_rotated_fullpage_table(
                    pg,
                    areas,
                    translate_tables=bool(job.translate_tables),
                    translate_figures=bool(job.translate_figures),
                ):
                    rotated_table_pages[number] = areas
    babel_pages = [p for p in pages if p not in rotated_table_pages]
    emit({"type": "measurement", "name": "原文布局保护索引", "seconds": active_clock(translator.control) - started})
    from linguafloat.document_artifacts import LayoutSnapshot, ReviewLayoutCheckpoint
    from linguafloat.document_source_fidelity import operator_maps, apply_operator_maps
    with open_document(job.source) as native:
        symbol_maps = operator_maps(native)
    symbol_key = ('arithmetic-cmap-v1-' if any(b'/VerifiedArithmetic' in data for data in symbol_maps.values())
                  else 'native-symbols-v3-' if symbol_maps else '')
    isolated_refs_key = ('preserve-isolated-references-v1-' if job.skip_references and
                         any(entries for _, entries in policy.scientific.references.values()) else '')
    from linguafloat.document_policy_key import build_layout_policy_key
    policy_key = build_layout_policy_key(
        babeldoc_version=babeldoc_version,
        settings={
            "skip_references": bool(job.skip_references),
            "contents_pages": bool(policy.contents_pages),
            "scientific_affected": bool(policy.scientific.affected),
            "recurring_footers": bool(policy.recurring_footers),
            "rotated_table_pages": bool(rotated_table_pages),
            "orcid_authors": any(p.get("restore_links") for plans in policy.frontmatter.values() for p in plans),
        },
        reference_boundary=job.reference_boundary if job.skip_references else None,
        skip_references=bool(job.skip_references),
        extra_tags=(symbol_key, isolated_refs_key, graphic_key),
    )
    snapshot = LayoutSnapshot(translator.store.path.parent, job, babel_pages, policy_key=policy_key)
    # Some engine stages recover from translation errors by retaining source text.
    # Record transport failures so such a document cannot be reported as successful.
    failures = []
    original_request = translator.request

    def guarded_request(messages, **kwargs):
        for paragraph in getattr(policy.active, "paragraphs", []):
            policy.request_keys[policy.pid(paragraph)].add(translator.cache_key(messages))
        try:
            return original_request(messages, **kwargs)
        except Exception as exc:
            from linguafloat.document_core import DocumentRequestError, recoverable_transport
            if kwargs.get("adaptive") and isinstance(exc, DocumentRequestError) and exc.timeout:
                raise
            if kwargs.get('recover_transport') and recoverable_transport(exc):
                # This exception belongs to the explicitly recoverable graph
                # pass after prose, not the body engine's fatal failure list.
                raise
            from linguafloat.document_failures import require_local
            try:
                require_local(exc)
            except Exception:
                failures.append(exc)
                raise
            for paragraph in ([] if getattr(policy.active, "batch", False) else getattr(policy.active, "paragraphs", [])):
                policy.retain_error(paragraph, exc, "翻译")
            raise

    translator.request = guarded_request
    emit({"type": "progress", "stage": "解析中", "value": None, "message": "加载 PDF 版式模型和字体（首次可能需要下载）"})
    started = active_clock(translator.control)
    config = build_babeldoc_config(job=job, translator=translator, policy=policy, output=output, pages=babel_pages) if babel_pages else None
    emit({"type": "measurement", "name": "版式引擎配置及资源初始化", "seconds": active_clock(translator.control) - started})

    def progress(**event):
        if event["type"].startswith("progress"):
            translator.control.checkpoint()
            value = event.get("stage_progress")
            stage_name = event.get("stage", "")
            name = stage_name.lower()
            stage = ("翻译中" if "translat" in name else "字体处理中" if "font" in name else
                     "保存中" if "sav" in name else "排版中" if "typeset" in name or "drawing" in name else "解析中")
            message = "PDF " + stage + " · " + stage_name + "（当前阶段）"
            done, total = event.get("stage_current"), event.get("stage_total")
            if stage_name == 'Parse Formulas and Styles' and isinstance(done, int) and total == len(babel_pages) and 0 <= done < total:
                message = f"公式与样式：已完成 {done}/{total} 页，正在处理原稿第 {babel_pages[done]+1} 页"
            emit({"type": "progress", "stage": stage, "stage_key": f"{event.get('part_index', 0)}:{stage_name}",
                  "work_done": event.get("stage_current"), "work_total": event.get("stage_total"),
                  "value": min(99, int(value)) if value is not None else None,
                  "progress_scope": "stage", "message": message})

    def _chunk_size_and_threshold():
        raw = os.environ.get("LINGUAFLOAT_PDF_CHUNK_PAGES", "20").strip()
        try:
            size = int(raw)
        except ValueError:
            size = 20
        if size <= 0:
            return 0, 0
        return max(5, size), max(30, size + 10)

    def _run_single_config(cfg, *, part_label: str = ""):
        def _chunk_progress(**event):
            if part_label and event.get("type", "").startswith("progress"):
                progress(**event)
                return
            progress(**event)

        with ProgressMonitor(babel.get_translation_stage(cfg), progress_change_callback=_chunk_progress,
                             finish_callback=lambda **_: None, cancel_event=threading.Event()) as monitor:
            try:
                final = babel.do_translate(monitor, cfg)
            except Exception:
                if failures:
                    raise failures[0]
                raise
        if failures:
            raise failures[0]
        path = getattr(final, "no_watermark_mono_pdf_path", None) or getattr(final, "mono_pdf_path", None)
        if not path or not Path(path).is_file():
            raise DocumentError("PDF 引擎未生成完整译文。")
        return Path(path)

    def run():
        # The pinned engine's async callback can lose its completion signal.
        # A synchronous worker is already off the GUI thread and returns reliably.
        if not babel_pages:
            path = Path(job.source)
        else:
            chunk_size, chunk_threshold = _chunk_size_and_threshold()
            native_repair = bool(getattr(translator, "_native_plan", None))
            has_full_snapshot = (not native_repair) and snapshot.path.is_file()
            chunks = (
                chunk_page_numbers(babel_pages, chunk_size=chunk_size, threshold=chunk_threshold)
                if (chunk_size > 0 and not native_repair and not has_full_snapshot)
                else [list(babel_pages)]
            )
            if len(chunks) <= 1:
                path = _run_single_config(config)
            else:
                nonlocal chunked_execution
                chunked_execution = True
                chunk_outputs = []
                chunk_dirs = []
                try:
                    for idx, chunk in enumerate(chunks, 1):
                        translator.control.checkpoint()
                        emit({
                            "type": "progress",
                            "stage": "解析中",
                            "stage_key": f"chunk-{idx}",
                            "value": None,
                            "message": f"长文档分段处理 · 第 {idx}/{len(chunks)} 段（原稿第 {chunk[0] + 1}–{chunk[-1] + 1} 页）",
                        })
                        chunk_dir = output / f".chunk-{idx}"
                        chunk_dir.mkdir(parents=True, exist_ok=True)
                        chunk_dirs.append(chunk_dir)
                        chunk_cfg = build_babeldoc_config(
                            job=job, translator=translator, policy=policy, output=chunk_dir, pages=chunk,
                        )
                        chunk_path = _run_single_config(chunk_cfg, part_label=f"第 {idx}/{len(chunks)} 段")
                        chunk_outputs.append((chunk, chunk_path))
                        policy.release_chunk_memory(chunk)
                        gc.collect()
                    merged_path = output / "_chunk_merged_mono.pdf"
                    path = merge_chunk_rendered_pdfs(
                        Path(job.source),
                        chunk_outputs,
                        merged_path,
                        policy.continuation_indices,
                        control=translator.control,
                    )
                finally:
                    for chunk_dir in chunk_dirs:
                        shutil.rmtree(chunk_dir, ignore_errors=True)
        # Release BabelDOC IL trees before PyMuPDF assembles large bilingual PDFs.
        gc.collect()
        emit({"type": "progress", "stage": "保存中", "stage_key": "assemble", "value": None, "message": "逐页恢复原文并生成输出"})
        return assemble_layout_pdf(job, all_pages, path, output, policy.continuation_indices,
                                   translator.control, policy.margin_references, policy.continuation_layout,
                                   policy.retained_regions,
                                   None if defer_graphics else enhancer.apply, emit=emit,
                                   body_checkpoint=body_checkpoint if job.workflow == "body" and not defer_graphics else None,
                                   rotated_table_pages=rotated_table_pages, translator=translator,
                                   running_footers=policy.recurring_footers, warnings=policy.warnings)
    def body_checkpoint(body, page_map):
        from linguafloat.document_postprocess import save_body_artifact
        save_body_artifact(output, job, body, page_map, translator)

    # This worker already provides process isolation and cancellation. Avoid the
    # engine spawning more Python processes for saving/subsetting on Windows.
    original_save = PDFCreater.save_pdf_with_timeout
    original_subset = PDFCreater.subset_fonts_in_subprocess
    original_render = PDFCreater.render_paragraph_to_char
    original_page_render = PDFCreater.create_render_units_for_page
    original_single, original_boxes = babel._do_translate_single, babel.fix_media_box
    media_boxes = {}
    restored = False
    chunked_execution = False
    paragraph_pages = {}

    def remember_boxes(document):
        if symbol_maps:
            apply_operator_maps(document,operator_maps(document))
        result = original_boxes(document)
        media_boxes.clear()
        media_boxes.update(result or {})
        return result

    review_segments = {}

    def save_snapshot(engine, docs):
        if Path(engine.translation_config.input_file).resolve() != Path(job.source).resolve():
            return
        if getattr(job,'post_review',False) and job.workflow=='body' and job.bilingual:
            from linguafloat.document_repair_output import capture_accepted
            capture_accepted(translator, docs)
        # Older snapshots can split a chemical base and subscript. Recover exact
        # original glyphs locally, without OCR, layout detection or model requests.
        # On fresh runs we already captured source_characters from the primary parse
        # pass; only fall back to a text-only re-parse (no vector curves) on replay.
        needs_source_geometry = any(part.pdf_formula
            for page in docs.page for paragraph in page.pdf_paragraph
            for part in paragraph.pdf_paragraph_composition)
        missing_source_chars = any(page.page_number not in policy.source_characters for page in docs.page)
        if needs_source_geometry and missing_source_chars:
            import copy as _copy
            from babeldoc.format.pdf.new_parser.native_parse import parse_prepared_pdf_with_new_parser_to_legacy_ir
            started = active_clock(translator.control)
            text_only_cfg = _copy.copy(engine.translation_config)
            text_only_cfg.enable_graphic_element_process = False
            with open_document(job.source) as original_pdf:
                original_docs = parse_prepared_pdf_with_new_parser_to_legacy_ir(
                    Path(job.source), config=text_only_cfg, doc_pdf=original_pdf)
            for orig_page in original_docs.page:
                policy.source_characters[orig_page.page_number] = orig_page.pdf_character
            emit({"type": "measurement", "name": "原始公式与符号字形恢复", "seconds": active_clock(translator.control) - started})
        if restored or chunked_execution:
            return
        if failures:
            raise failures[0]
        if policy.review_trace:
            from linguafloat.document_review import segment_trace
            targets = {id(p): p.unicode or '' for page in docs.page for p in page.pdf_paragraph}
            for identity, (number, box, role, source) in policy.review_trace.items():
                row = segment_trace(number, box, role, source, targets.get(identity, ''),
                                    requested=bool(policy.request_keys.get(identity)),
                                    rejected=identity in policy.failed_paragraphs)
                review_segments[row['id']] = row
            policy.review_trace.clear()
        partial = bool(policy.failed_paragraphs)
        if partial:
            from linguafloat.document_preflight import review_enabled
            if not review_enabled(job):
                return
        started = active_clock(translator.control)
        try:
            snapshot.graphic_context = translator.graphic_context.records
            snapshot.quantity_reviews = [w for w in policy.warnings if '待核验' in w]
            snapshot.source_context = [dict(text=b.text, role=b.role, section=b.section)
                                       for b in translator.source_context.blocks]
            if partial:
                checkpoint = ReviewLayoutCheckpoint(snapshot, output, docs, policy)
                if checkpoint.snapshot.save(docs, engine.translation_config, media_boxes):
                    translator._partial_review_layout = checkpoint
            else:
                snapshot.save(docs, engine.translation_config, media_boxes)
        except (OSError, ValueError, TypeError):
            policy.warnings.append("译后排版缓存未能保存；译文请求缓存仍保留。")
        finally:
            emit({"type": "measurement", "name": "保存译后中间数据", "seconds": active_clock(translator.control) - started})

    def single(monitor, translation_config):
        nonlocal restored
        if not chunked_execution and Path(translation_config.input_file).resolve() == Path(job.source).resolve():
            translator.control.checkpoint()
            started = active_clock(translator.control)
            native_repair = bool(getattr(translator, '_native_plan', None))
            partial = getattr(translator, '_partial_review_layout', None) if native_repair else None
            cached = (partial.load(snapshot, translation_config, emit) if partial is not None
                      else snapshot.load(translation_config, emit))
            if cached and partial is None:
                from linguafloat.document_geometry import stale_split_caption
                if any(stale_split_caption(page, policy.native_blocks.get(page.page_number, ()))
                       for page in cached[0].page):
                    cached = None
            emit({"type": "measurement", "name": "读取译后中间数据", "seconds": active_clock(translator.control) - started})
            # Caption regrouping needs original glyphs and belongs to source parsing.
            # Do not discard accepted translations when replaying an older snapshot.
            if cached:
                from babeldoc.format.pdf.document_il.midend.typesetting import Typesetting
                restored = True
                docs, prepared, boxes = cached
                loaded = partial.snapshot if partial is not None else snapshot
                if partial is not None:
                    partial.restore_policy(docs, policy)
                else:
                    policy.warnings.extend(loaded.quantity_reviews)
                translator.graphic_context.restore(loaded.graphic_context)
                from linguafloat.document_context import SourceBlock
                translator.set_source_context(SourceBlock(**b) for b in loaded.source_context)
                translation_config.progress_monitor = monitor
                emit({"type": "progress", "stage": "排版中", "stage_key": "snapshot",
                      "value": None, "message": ("复用本次底稿纠正合格段落，保留未译状态" if partial is not None
                                                   else "复用完整译后数据，跳过解析、版面识别和 API 翻译")})
                emit({"type": "measurement", "name": ("本次局部纠正底稿命中" if partial is not None
                                                         else "译后中间数据缓存命中"), "seconds": 0})
                Typesetting(translation_config).typesetting_document(docs)
                result = PDFCreater(prepared, docs, translation_config, boxes).write(translation_config)
                result.original_pdf_path = translation_config.input_file
                return result
            if native_repair:
                from linguafloat.document_native_review import ReviewLayoutUnavailable
                raise ReviewLayoutUnavailable('局部纠正缺少匹配的排版底稿，未重新翻译。')
        return original_single(monitor, translation_config)

    policy.before_layout = save_snapshot

    export_formulas = {}
    def render_page(creater, page, translation_config):
        export_formulas[page.page_number] = [dict(box=[a.box.x,a.box.y,a.box.x2,a.box.y2]) for a in getattr(page,'page_layout',[])
                                            if a.class_name=='isolate_formula' and a.box and (a.conf or 0)>=.6]
        for paragraph in page.pdf_paragraph:
            paragraph_pages[id(paragraph)] = page.page_number + 1
            policy.paragraph_pages[policy.pid(paragraph)] = page
        return original_page_render(creater, page, translation_config)

    def render(creater, paragraph):
        try:
            characters = original_render(creater, paragraph)
            check_layout_paragraph(
                paragraph,
                characters,
                paragraph_pages.get(id(paragraph)),
                floor_override=policy.compact_cell_floors.get(policy.pid(paragraph)),
            )
        except Exception as exc:
            policy.retain_error(paragraph, exc, "绘制/校验")
            return []
        return characters

    def save(pdf, output_path, translation_config, garbage=1, deflate=True,
             clean=True, deflate_fonts=True, linear=False, timeout=120, tag=""):
        translator.control.checkpoint()
        started = active_clock(translator.control)
        try:
            pdf.save(str(output_path), garbage=garbage, deflate=deflate, clean=clean,
                     deflate_fonts=deflate_fonts, linear=linear)
        finally:
            emit({"type": "measurement", "name": "引擎 PDF 保存", "seconds": active_clock(translator.control) - started})
        return True

    def subset(pdf, translation_config, tag):
        translator.control.checkpoint()
        policy.append_continuations(pdf, translation_config)
        started = active_clock(translator.control)
        try:
            pdf.subset_fonts()
        finally:
            emit({"type": "measurement", "name": "字体子集处理", "seconds": active_clock(translator.control) - started})
        return pdf

    from babeldoc.format.pdf.document_il.backend import pdf_creater as cmap_backend
    from babeldoc.format.pdf.new_parser import native_parse as native_parse_mod
    from linguafloat.document_babeldoc_patch import BabelDocPatchTransaction
    from linguafloat.document_fonts import keep_mapped_spaces
    original_make_cmap = cmap_backend.make_tounicode
    original_parse_ir = native_parse_mod.parse_prepared_pdf_with_new_parser_to_legacy_ir

    def capture_source_characters(temp_pdf_path, *, config, doc_pdf):
        docs = original_parse_ir(temp_pdf_path, config=config, doc_pdf=doc_pdf)
        for p in getattr(docs, "page", ()):
            if p.page_number not in policy.source_characters:
                policy.source_characters[p.page_number] = list(p.pdf_character)
        return docs

    pdf_tx = (
        BabelDocPatchTransaction()
        .add(cmap_backend, "make_tounicode", keep_mapped_spaces(original_make_cmap))
        .add(native_parse_mod, "parse_prepared_pdf_with_new_parser_to_legacy_ir", capture_source_characters)
        .add(PDFCreater, "save_pdf_with_timeout", staticmethod(save))
        .add(PDFCreater, "subset_fonts_in_subprocess", staticmethod(subset))
        .add(PDFCreater, "render_paragraph_to_char", render)
        .add(PDFCreater, "create_render_units_for_page", render_page)
        .add(babel, "_do_translate_single", single)
        .add(babel, "fix_media_box", remember_boxes)
    )
    try:
        from linguafloat.document_fonts import BabelDOCFontPolicy
        with pdf_tx, BabelDOCFontPolicy(job.chinese_font, job.latin_font) as fonts:
            from linguafloat.document_fast_parse import fast_pdf_parsing
            from linguafloat.document_formula_boundaries import formula_boundaries
            from linguafloat.document_formula_index import indexed_formula_shapes
            from linguafloat.document_form_clip import visible_form_characters
            with policy, fast_pdf_parsing(), formula_boundaries(), indexed_formula_shapes(translator.control.checkpoint), visible_form_characters(policy.geometry_repairs):
                paths = run()
        report = {"minimum_body_pt": 6, "paragraphs": policy.records, "warnings": policy.warnings,"export_formulas":export_formulas,
             "font_policy": fonts.report(), "render_policy_key": snapshot.render_key,
             "normal_preserved_regions": {number: [r for r in regions if r.get("kind") == "graphic_source"]
                                          for number, regions in policy.retained_regions.items()},
             "reference_boundary": job.reference_boundary,
             "geometry_repairs": policy.geometry_repairs,
             "continuations": dict(policy.continuation_indices),
             "continuation_layout": dict(policy.continuation_layout),
             "review_trace": list(review_segments.values()),
             "mode": "strict_layout", "untranslated_regions": {
                 number:pending for number,regions in policy.retained_regions.items()
                 if (pending := [r for r in regions if r.get("kind")!="graphic_source"])},
             "margin_references": dict(policy.margin_references)}
        enhancer.report(report)
        (output / "layout-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        return paths, list(dict.fromkeys(policy.warnings))
    finally:
        translator.request = original_request


def continuation_clip(rendered, index, info):
    import pymupdf as fitz
    source = rendered[index]
    rect = fitz.Rect(info["box"]) * source.transformation_matrix * source.rotation_matrix
    return (rect + (-2, -2, 2, 2)) & source.rect


def append_reference_page(fragment, rendered, number, references, control, indices=(), layout=()):
    """Add a separate reference gutter; original page content stays at 100% scale."""
    import pymupdf as fitz
    source = rendered[number]
    entries = []
    for reference in references:
        index = reference.get("content_index")
        clip = continuation_clip(rendered, indices[index], layout[index]) if index is not None else None
        entries.append((reference, clip, max(42, (clip.height + 46) if clip else 42)))
    height = max(source.rect.height, 110, max(item[2] for item in entries) + 60)
    column_width = 180 if any(clip for _, clip, _ in entries) else 156
    column, cursor = 0, 40
    positions = []
    for reference, clip, slot in entries:
        if cursor + slot > height - 16:
            column, cursor = column + 1, 40
        positions.append((reference, clip, column, cursor))
        cursor += slot
    page = fragment.new_page(width=source.rect.width + column_width * (column + 1), height=height)
    if source.get_contents():
        page.show_pdf_page(source.rect, rendered, number)
    for column in range(column + 1):
        x = source.rect.width + column * column_width
        page.draw_line((x + 5, 12), (x + 5, page.rect.height - 12), color=(.7, .7, .7), width=.5)
        page.insert_text((x + 13, 24), "Supplementary translations", fontsize=9)
    for reference, clip, column, cursor in positions:
        control.checkpoint()
        x = source.rect.width + column * column_width + 13
        y = cursor + 6
        page.insert_text((x, y), reference["marker"], fontsize=9)
        if clip:
            content_index = indices[reference["content_index"]]
            destination = fitz.Rect(x, y + 5, x + clip.width, y + 5 + clip.height)
            page.show_pdf_page(destination, rendered, content_index, clip=clip)
            y += clip.height + 7
        # IL uses bottom-left coordinates; transform to the displayed page.
        rect = fitz.Rect(reference["box"]) * source.transformation_matrix * source.rotation_matrix
        rect = rect & source.rect
        if not rect.is_empty:
            page.draw_rect(rect, color=(.15, .4, .65), width=.5, dashes="[2 2] 0")
        page.insert_text((x, y + 12), f"Source p.{number + 1}, outlined area", fontsize=7)
        page.insert_text((x, y + 23), f"x={rect.x0:.1f}, y={rect.y0:.1f} pt (top-left)", fontsize=7)


def append_packed_continuations(fragment, rendered, number, indices, layout, control):
    """Flow deferred paragraphs into shared pages while preserving rendered glyphs."""
    import pymupdf as fitz
    page = None
    y = 0
    original = rendered[number]
    for offset, (index, info) in enumerate(zip(indices, layout)):
        control.checkpoint()
        if info["inline"]:
            continue
        clip = continuation_clip(rendered, index, info)
        required = 18 + clip.height + 14
        if page is None or y + required > page.rect.height - 32:
            page = fragment.new_page(width=max(original.rect.width, clip.width + 80),
                                     height=max(original.rect.height, required + 80))
            page.insert_text((40, 24), f"Original page {number + 1} | Additional translations", fontsize=9)
            y = 46
        page.insert_text((40, y + 10), f"[P{number + 1}-{offset + 1}]", fontsize=9)
        page.show_pdf_page(fitz.Rect(40, y + 18, 40 + clip.width, y + 18 + clip.height),
                           rendered, index, clip=clip)
        y += required


def _proven_offpage_text(page, box, region):
    """Only omit painting a real, fully off-sheet text run in native coordinates."""
    import pymupdf as f
    import math
    if (region.get('kind') or region.get('stage') not in {'翻译','排版'} or region.get('coordinates')!='bottom-left'
            or page.rotation or page.cropbox.tl!=f.Point(0,0) or box.is_empty or not all(map(math.isfinite,box))
            or box.intersects(page.rect)):
        return False
    glyphs=[f.Rect(c[3]) for run in page.get_texttrace() for c in run['chars']
            if not chr(c[0]).isspace() and f.Rect(c[3]).intersects(box)]
    if not glyphs or any(g.intersects(page.rect) for g in glyphs):return False
    bounds=f.Rect(glyphs[0]);
    for g in glyphs[1:]:bounds|=g
    # Layout boxes can include leading above/below the ink. Do not relax the
    # off-sheet requirement or the left/right source glyph checks.
    return (abs(box.x0-bounds.x0)<=2.5 and abs(box.x1-bounds.x1)<=2.5
            and max(abs(box.y0-bounds.y0),abs(box.y1-bounds.y1))<=max(2.5,min(8.0,bounds.height*.5)))


def assemble_layout_pdf(job, pages, rendered_path, output, continuation_indices, control, margin_references=None,
                        continuation_layout=None, retained_regions=None, enhance=None, emit=None, body_checkpoint=None,
                        rotated_table_pages=None, translator=None, running_footers=None, warnings=None):
    """Group each translated page and its continuations with the correct original."""
    import pymupdf as fitz
    from linguafloat.document_metrics import active_clock
    def progress(message, number=None):
        control.checkpoint()
        if emit:
            emit({"type": "progress", "stage": "保存中", "stage_key": "assemble", "value": None,
                  "message": message, "page": None if number is None else number + 1})

    def measured(name, started, number=None):
        if emit:
            emit({"type": "measurement", "name": name, "seconds": active_clock(control) - started,
                  "page": None if number is None else number + 1})
    paths = []
    page_map = []
    with open_document(job.source) as source, fitz.open(rendered_path) as rendered, fitz.open() as mono, fitz.open() as dual:
        bilingual_map = []

        def append_dual(number, fragment):
            start = len(dual)
            append_bilingual(dual, source, number, fragment, job.bilingual_layout)
            bilingual_map.append(dict(source=number, start=start, count=len(dual) - start))

        publication = {}
        masthead = None
        if 0 in pages and not reference_page_only(job.reference_boundary if job.skip_references else {}, 0):
            from linguafloat.document_masthead import repair_masthead
            started = active_clock(control)
            masthead = repair_masthead(source[0], rendered[0], control,
                                       (getattr(job,'chinese_font',''), getattr(job,'latin_font','')))
            if masthead and emit:
                emit(dict(type='measurement', name='期刊刊头重排',
                          seconds=active_clock(control) - started, **masthead))
        if job.target == 'zh-Hans' and getattr(job,'chinese_font','') and getattr(job,'latin_font',''):
            from linguafloat.document_publication import repair_dates, repair_author_identifiers
            for number in pages:
                control.checkpoint()
                if rotated_table_pages and number in rotated_table_pages:
                    continue
                details=[]
                dates=repair_dates(source[number],rendered[number],(job.chinese_font,job.latin_font))
                if dates:details.extend(dates)
                contacts=repair_author_identifiers(source[number],rendered[number],(job.chinese_font,job.latin_font))
                if contacts:details.extend(contacts)
                if details:publication[number]=dict(dates=dates,contacts=contacts)
        from linguafloat.document_running_header import (
            recurring_footers,
            recurring_headers,
            restore_footer_links,
            restore_headers,
        )
        running_headers = recurring_headers(source)
        if running_footers is None:
            running_footers = recurring_footers(source)
        for ordinal, number in enumerate(pages, 1):
            control.checkpoint()
            page_started = active_clock(control)
            progress(f"恢复与合成第 {ordinal}/{len(pages)} 页（原始第 {number + 1} 页）", number)
            if reference_page_only(job.reference_boundary if job.skip_references else {}, number):
                with fitz.open() as fragment:
                    fragment.insert_pdf(source, from_page=number, to_page=number)
                    from linguafloat.document_running_header import preserve_tagged_hyphens
                    preserve_tagged_hyphens(source[number],fragment[0])
                    page_map.append(dict(source=number, start=len(mono), count=len(fragment), selected=False))
                    mono.insert_pdf(fragment)
                    if job.bilingual:
                        append_dual(number, fragment)
                measured("输出页面合成", page_started, number)
                continue
            if rotated_table_pages and number in rotated_table_pages:
                from linguafloat.document_rotated_tables import build_rotated_table_page
                with build_rotated_table_page(source, number, rotated_table_pages[number], translator, job,
                                              warnings=warnings) as fragment:
                    page_map.append(dict(source=number, start=len(mono), count=len(fragment), selected=True))
                    mono.insert_pdf(fragment)
                    if job.bilingual:
                        append_dual(number, fragment)
                measured("输出页面合成", page_started, number)
                continue
            with fitz.open() as fragment:
                indices = continuation_indices.get(number, [])
                layout = (continuation_layout or {}).get(number)
                if layout is not None and len(layout) != len(indices):
                    raise DocumentError(f"[PDF 补充译文索引不一致] 原始第 {number + 1} 页，已停止输出以避免漏字；译文缓存保留。")
                for index in [number, *([] if layout is not None else indices)]:
                    if index == number and (margin_references or {}).get(number):
                        append_reference_page(fragment, rendered, number, margin_references[number], control, indices, layout or [])
                    else:
                        fragment.insert_pdf(rendered, from_page=index, to_page=index)
                if layout is not None:
                    append_packed_continuations(fragment, rendered, number, indices, layout, control)
                source_rotated = bool(source[number].rotation)
                if fragment[0].rotation:
                    # Normalize rotated pages (90/180/270) before redaction, source
                    # recovery, and enhancement so display coordinates past unrotated
                    # mediabox width are never clipped.
                    fragment[0].remove_rotation()
                started = active_clock(control)
                regions = (retained_regions or {}).get(number, [])
                skipped_offpage=set()
                draw_regions=[]
                for region in regions:
                    control.checkpoint()
                    original = source[number]
                    if publication.get(number,{}).get('contacts'):
                        from linguafloat.document_publication import is_replaced_identifier
                        if is_replaced_identifier(original,region,publication[number]['contacts']):
                            continue
                    rect = fitz.Rect(region["box"]) * original.transformation_matrix * original.rotation_matrix
                    if fragment[0].rect != original.rect:
                        raise DocumentError(f"[原文区域恢复失败] 原始第 {number + 1} 页，成品页与原页尺寸不一致。"
                                            f"区域类型 {region.get('kind') or region.get('stage')}，原始框 {region['box']}，"
                                            f"原页 {tuple(original.rect)}，成品页 {tuple(fragment[0].rect)}。未发布不完整结果。")
                    if not rect.intersects(original.rect) and _proven_offpage_text(original, rect, region):
                        region['display_scope'] = 'outside-source-page'
                        skipped_offpage.add(id(region))
                        continue  # Keep the diagnostic and its coordinates; no drawable source area.
                    rect &= original.rect
                    if rect.is_empty:
                        raise DocumentError(f"[原文区域恢复失败] 原始第 {number + 1} 页，恢复区域完全位于页面外且未匹配到源页外字形。"
                                            f"区域类型 {region.get('kind') or region.get('stage')}，原始框 {region['box']}，"
                                            f"原页 {tuple(original.rect)}。未发布不完整结果。")
                    draw_regions.append((region,rect))
                # 刊名页眉没有送译，原位应当是空白：直接贴回原文，省去整页擦除。
                from linguafloat.document_clip import show_source_region
                for item in [r for r in draw_regions if r[0].get('preserve_reason') == 'recurring_header']:
                    pixels = fragment[0].get_pixmap(clip=item[1], colorspace=fitz.csGRAY, alpha=False)
                    if min(pixels.samples, default=0) == 255 and not fragment[0].get_textbox(item[1]).strip():
                        show_source_region(fragment[0], item[1], source, number, actual_text=item[0].get('actual_text'))
                        draw_regions.remove(item)
                if draw_regions:
                    from linguafloat.document_clip import prepare_text_redaction
                    prepare_text_redaction(fragment[0])
                def _outside_chars_snapshot(page_obj, clip_rect, margin=1.5):
                    out = {}
                    raw = page_obj.get_text("rawdict", flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)
                    for blk in raw.get("blocks", ()):
                        if blk.get("type") != 0:
                            continue
                        for ln in blk.get("lines", ()):
                            for sp in ln.get("spans", ()):
                                for ch in sp.get("chars", ()):
                                    c = ch.get("c", "")
                                    if not c or c.isspace():
                                        continue
                                    bx0, by0, bx1, by1 = ch["bbox"]
                                    cx, cy = (bx0 + bx1) / 2, (by0 + by1) / 2
                                    if (cx < clip_rect.x0 - margin or cx > clip_rect.x1 + margin
                                            or cy < clip_rect.y0 - margin or cy > clip_rect.y1 + margin):
                                        key = (round(cx, 1), round(cy, 1), c)
                                        out[key] = out.get(key, 0) + 1
                    return out
                for region,rect in draw_regions:
                    control.checkpoint()
                    outside_before = _outside_chars_snapshot(fragment[0], rect) if region.get("kind") == "graphic_source" else None
                    if region.get("kind")=="graphic_source":
                        fragment[0].add_redact_annot(rect,fill=False,cross_out=False)
                        fragment[0].apply_redactions(images=0,graphics=0,text=0)
                        # Replace the whole graphic with the original vector/image content,
                        # rather than layering it over glyphs shifted by the body engine.
                        fragment[0].draw_rect(rect,color=None,fill=(1,1,1),overlay=True)
                    else:
                        # Clear partially emitted glyphs before restoring the exact source.
                        fragment[0].add_redact_annot(rect, fill=(1,1,1), cross_out=False)
                        fragment[0].apply_redactions(images=0, graphics=0, text=0)
                    from linguafloat.document_clip import show_source_region
                    show_source_region(fragment[0],rect,source,number,actual_text=region.get('actual_text'))
                    if outside_before is not None:
                        outside_after = _outside_chars_snapshot(fragment[0], rect)
                        lost = sum(max(0, cnt - outside_after.get(k, 0)) for k, cnt in outside_before.items())
                        if lost > 0:
                            region["redaction_outside_loss"] = lost
                            import logging
                            logging.getLogger(__name__).warning(
                                "Graphic source redaction on page %d dropped %d outside-centered glyphs near %s",
                                number + 1, lost, tuple(round(v, 1) for v in rect),
                            )
                measured("局部原文恢复", started, number)
                if enhance:
                    enhance(source[number],fragment[0])
                native_tables = [r for r in regions if r.get('native_vertical_table')]
                if native_tables:
                    from linguafloat.document_graphic_layout import native_grid_cells
                    from linguafloat.document_native_identifiers import restore_field_copy, table_field_cells
                    for region in native_tables:
                        cells = native_grid_cells(source[number], region['native_vertical_table'])
                        restore_field_copy(source[number], fragment[0], table_field_cells(source[number], cells))
                if any(r.get('preserve_reason')=='inline_publication' for r in regions):
                    from linguafloat.document_inline_publication import rows, write_row
                    for row in rows(source[number]):
                        write_row(fragment[0],row)
                from linguafloat.document_accents import repair_typeset_words
                repair_typeset_words(source[number],fragment[0])
                if publication.get(number,{}).get('contacts'):
                    for link in source[number].get_links():
                        if link.get('kind') != fitz.LINK_URI or not link.get('uri'):
                            continue
                        uri=link['uri']
                        if uri.startswith('mailto:'):
                            found=fragment[0].search_for(uri[7:])
                            if len(found)==1:
                                fragment[0].insert_link({'kind':fitz.LINK_URI,'from':found[0],'uri':uri})
                        elif uri.startswith('https://') and 'orcid.org/' not in uri:
                            native=source[number].get_textbox(fitz.Rect(link['from'])).strip()
                            if native.startswith('https://'):
                                found=fragment[0].search_for(native)
                                if len(found)==1:
                                    fragment[0].insert_link({'kind':fitz.LINK_URI,'from':found[0],'uri':uri})
                started = active_clock(control)
                if job.skip_references and reference_boxes(job.reference_boundary, number):
                    boxes=reference_boxes(job.reference_boundary,number)
                    if job.reference_boundary.get('evidence')=='cropped-terminal-numbered-columns':
                        from linguafloat.document_source_fidelity import restore_columns
                        restore_columns(fragment[0],source[number],boxes)
                    else:
                        from linguafloat.document_references import retain_pdf_tail
                        retain_pdf_tail(fragment[0], source[number], dict(boxes=boxes))
                measured("参考文献原文恢复", started, number)
                from linguafloat.document_publisher_footer import restore_publisher_footer
                restore_publisher_footer(source[number], fragment[0])
                if number in running_headers:
                    restore_headers(source,number,fragment[0],running_headers[number])
                if number in running_footers:
                    restore_footer_links(source[number], fragment[0], [b for b, _ in running_footers[number]])
                # Inspect the actual content before adding diagnostic ink near adjacent fields.
                from linguafloat.document_publisher_footer import restore_printed_urls
                restore_printed_urls(source[number], fragment[0])
                from linguafloat.document_publisher_footer import restore_contact_labels
                restore_contact_labels(source[number],fragment[0],job.target,(getattr(job,'chinese_font',''),getattr(job,'latin_font','')))
                # Restore external links before drawing red diagnostic boxes so
                # nearby markup ink does not invalidate native pixel matching.
                from linguafloat.document_link_anchors import restore as restore_external_anchors
                restore_external_anchors(source[number],fragment[0])
                from linguafloat.document_failures import mark_pdf
                progress(f"定位未翻译标记 · 第 {ordinal}/{len(pages)} 页", number)
                started = active_clock(control)
                mark_targets = [r for r in regions if id(r) not in skipped_offpage]
                if source_rotated and mark_targets:
                    original_page = source[number]
                    mtx = original_page.transformation_matrix * original_page.rotation_matrix
                    mapped = []
                    for r in mark_targets:
                        copy_r = dict(r)
                        if copy_r.get("coordinates", "bottom-left") == "bottom-left":
                            copy_r["box"] = list(fitz.Rect(copy_r["box"]) * mtx)
                            copy_r["coordinates"] = "top-left"
                        mapped.append((r, copy_r))
                    mark_pdf(fragment[0], [c for _, c in mapped], number, control=control)
                    for orig_r, copy_r in mapped:
                        for k in ("id", "label_box", "outline_segments", "marked"):
                            if k in copy_r:
                                orig_r[k] = copy_r[k]
                else:
                    mark_pdf(fragment[0], mark_targets, number, control=control)
                measured("未翻译区域标记", started, number)
                started = active_clock(control)
                if number == 0 and masthead:
                    from linguafloat.document_masthead import restore_masthead_actions
                    restore_masthead_actions(fragment[0], masthead['links'])
                page_map.append(dict(source=number, start=len(mono), count=len(fragment), selected=True))
                mono.insert_pdf(fragment)
                if number == 0 and masthead:
                    restore_masthead_actions(mono[page_map[-1]['start']], masthead['links'])
                if job.bilingual:
                    append_dual(number, fragment)
                contacts=publication.get(number,{}).get('contacts',[])
                if contacts:
                    from linguafloat.document_publication import draw_author_identifiers
                    fonts=(job.chinese_font,job.latin_font)
                    draw_author_identifiers(mono[page_map[-1]['start']],contacts,fonts)
                    if job.bilingual:
                        first=len(dual)-len(fragment)
                        offset=((0,0) if job.bilingual_layout=='alternating' else
                                (source[number].rect.width+20,26))
                        draw_author_identifiers(dual[first],contacts,fonts,offset=offset)
                measured("单语与双语页面合成", started, number)
                measured("输出页面合成", page_started, number)
        if job.bilingual:
            started = active_clock(control)
            progress("恢复双语原文面板的跨页跳转")
            links = restore_bilingual_source_links(dual, source, bilingual_map, job.bilingual_layout, control)
            if emit:
                emit(dict(type='measurement', name='双语原文跳转恢复',
                          seconds=active_clock(control) - started, **links))
        if body_checkpoint:
            body_checkpoint(mono, page_map)
        for enabled, label, document in ((job.mono, "译文", mono), (job.bilingual, "双语", dual)):
            if enabled:
                target = output / f"{Path(job.source).stem}.{label}.pdf"
                progress(f"整理 PDF 资源并写入{label}文件")
                started = active_clock(control)
                save_composed_pdf(document, target)
                measured(f"{label}资源整理及写入", started)
                paths.append(str(target))
    return paths
