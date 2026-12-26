"""Inspect delivered side-by-side PDFs independently of worker paragraph detection."""
from collections import Counter, defaultdict
import json
import re
import sys
from pathlib import Path

import pymupdf as pdf

from check_pdf_sample import compare

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from linguafloat.document_terms import confused_term

HEADER = re.compile(r'Original (\d+)\s*\|\s*Translation (\d+)/(\d+)')
PROSE = re.compile(r'\b(?:we (?:found|used|observed)|were (?:used|measured|determined)|results (?:showed|suggest))\b', re.I)


def compact(text):
    return ' '.join(text.split())


def acceptance_date_mismatch(source, target):
    from email.utils import parsedate
    src = re.findall(r'\bAccepted\s*:?\s*([A-Za-z]{3,9})\s+(\d{1,2}),\s*(\d{4})\b',source,re.I)
    date = r'(?<!\d)(\d{1,4})年(\d{1,2})月(\d{1,2})日'
    label = r'(?:接收|接受|录用)'
    text = re.sub(r'\s+', '', target)
    dates = re.findall(date+label,text) + re.findall(label+r'(?:日期)?[:：]?'+date,text)
    if len(src) != 1 or len(dates) != 1:
        return None
    month,day,year = src[0]
    original = parsedate(f'{day} {month} {year} 00:00:00 GMT')
    actual = tuple(map(int,dates[0]))
    if original and actual != original[:3]:
        return f'Accepted {month} {day}, {year}；译文接受日期 {actual[0]}年{actual[1]}月{actual[2]}日'


_ELLIPSIS = re.compile(r'(?:[…⋯]\s*)+|\.(?:\s?\.){2,}|。{3,}')


def added_ellipsis(source, target):
    """译文比原文多出省略号，多半是模型拿它代替了没译出的内容。"""
    before, after = len(_ELLIPSIS.findall(source)), len(_ELLIPSIS.findall(target))
    if after <= before:
        return ''
    shown = [re.sub(r'\s+', ' ', target[max(0, m.start()-14):m.end()+14]) for m in _ELLIPSIS.finditer(target)][:5]
    return f'原文 {before} 处省略号，译文 {after} 处：' + '；'.join(shown)


def narrative(text):
    words = re.findall(r"[A-Za-z]+",text.lower())
    if len(words)<15: return False
    if PROSE.search(text): return True
    if re.search(r'https?://|\bdoi:|\bISBN\b|©|all rights reserved',text,re.I): return False
    # Evidence of a sentence, not just a long list of authors, entities or symbols.
    connectors = {'the','that','than','which','these','those','from','with','after','before','when','between'}
    return len(connectors.intersection(words))>=3 and bool(re.search(
        r'\b(?:was|were|had|has|is|are|can|could|showed|contained|remained|increased|decreased)\b',text,re.I))


def interrupted_probability(source, target):
    for op,dec in re.findall(r'\b[Pp]\s*([<≤=>≥])\s*0\.(\d+)\b',source):
        if re.search(r'[Pp]\s*'+re.escape(op)+r'\s*0\s*[\u3400-\u9fff][^。；;\d]{0,40}?[（(]?\.'+dec+r'(?!\d)',target):
            return f'P {op} 0.{dec} 的小数被译文文字隔开'


def _cached_words(page, cache):
    key = (id(page.parent), page.number)
    words = cache.get(key)
    if words is None:
        words = page.get_text("words")
        cache[key] = words
    return words


def _textbox_fast(page, rect, words_cache):
    r = pdf.Rect(rect)
    out = []
    for w in _cached_words(page, words_cache):
        wr = pdf.Rect(w[:4])
        inter = wr & r
        if inter.is_empty:
            continue
        cx, cy = (wr.x0 + wr.x1) / 2, (wr.y0 + wr.y1) / 2
        if r.contains(pdf.Point(cx, cy)) or (wr.get_area() > 0 and inter.get_area() / wr.get_area() >= 0.5):
            out.append(w[4])
    return " ".join(out)


def split_prose_review(before, after, first_sheet, next_sheet, words_cache=None):
    """Flag, not translate, source word halves retained across consecutive pages."""
    def lines(page):
        for block in page.get_text('dict',flags=0)['blocks']:
            for line in block.get('lines',[]):
                if line.get('dir')==(1.0,0.0):
                    yield pdf.Rect(line['bbox']),''.join(s['text'] for s in line['spans']).strip()
    first=list(lines(before));second=list(lines(after))
    vocabulary=set(re.findall('[a-z]{4,}',' '.join(text for _,text in first+second).lower()))
    def retained(sheet,source,box,term):
        # Inspect the finished translation panel only, near the corresponding source line.
        off=(source.rect.width+20,26)*2
        rect = ((box+(-7,-6,7,6)) & source.rect)+off
        text = _textbox_fast(sheet, rect, words_cache) if words_cache is not None else sheet.get_textbox(rect)
        return bool(re.search('[\u3400-\u9fff]',text) and re.search(r'(?<![a-zA-Z])'+re.escape(term)+r'(?![a-zA-Z])',text))
    findings=[]
    for box,text in first:
        m=re.search(r'\b([a-z]{3,})[-‐]$',text)
        if not m or not retained(first_sheet,before,box,m[0]):continue
        for start,line in second:
            n=re.match(r'([a-z]{2,})\s+[a-zA-Z]',line)
            if start.y0>after.rect.height/3 or not n:continue
            word=m[1]+n[1]
            if word in vocabulary and retained(next_sheet,after,start,n[1]):
                findings.append(dict(word=word,box=list(box),continuation_box=list(start)))
    return findings


def _page_font_names(page):
    return {
        s['font']
        for b in page.get_text('dict', flags=0)['blocks']
        if b.get('type') == 0
        for ln in b.get('lines', ())
        for s in ln.get('spans', ())
        if s.get('text', '').strip()
    }


def _white_rects(target, drawings=None):
    drs = drawings if drawings is not None else target.get_drawings()
    return [
        dr['rect'] for dr in drs
        if dr.get('fill') and all(c >= 0.98 for c in dr['fill']) and dr['rect'].get_area() >= 100
    ]


def _detect_glyph_overlaps(original, target, *, white_rects=None):
    """Detect translated-vs-original strong visible bbox collisions (>=45%), excluding clipped layers and inter-line whitespace."""
    orig_fonts = _page_font_names(original)
    if white_rects is None:
        white_rects = _white_rects(target)
    # Use default dict flags (excluding images) so spans clipped away by PDF clipping paths are not falsely read as visible.
    visible_flags = pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES
    trans_spans, orig_spans = [], []
    for b in target.get_text('dict', flags=visible_flags)['blocks']:
        if b.get('type') != 0:
            continue
        for ln in b.get('lines', ()):
            for s in ln.get('spans', ()):
                txt = s.get('text', '').strip()
                if not txt:
                    continue
                r = pdf.Rect(s['bbox'])
                if r.is_empty or min(r.width, r.height) < 3.5:
                    continue
                font = s['font']
                is_trans = (
                    font not in orig_fonts
                    or any(k in font for k in ('SourceHan', 'NotoSerif', 'NotoSans', 'SimSun', 'MicrosoftYaHei'))
                )
                if is_trans:
                    trans_spans.append((r, font, txt))
                else:
                    # Skip original spans buried under whiteout patches (e.g. publisher footer/URL overlays).
                    if any(not (r & wr).is_empty and (r & wr).get_area() / r.get_area() >= 0.6 for wr in white_rects):
                        continue
                    orig_spans.append((r, font, txt))
    hits = []
    display = None
    for tr, tf, tt in trans_spans:
        tcy = (tr.y0 + tr.y1) / 2
        for orr, of, ot in orig_spans:
            inter = tr & orr
            if inter.is_empty:
                continue
            min_area = min(tr.get_area(), orr.get_area())
            if min_area > 0 and inter.get_area() / min_area >= 0.45:
                # Ignore tiny single-character math operator/subscript micro-nudges
                if len(ot) == 1 and ot in '−-+=⊥*′·' and len(tt) > 1:
                    continue
                # Ignore math superscript/subscript corners grazing a leading Chinese comma/period
                if len(ot) <= 2 and tt[0] in '，。；、：）' and inter.width < 6.0 and orr.height < tr.height * 0.72:
                    continue
                # Verify actual rendered ink inside the intersection when the two lines have distinct vertical centers
                # (catches true vertical ink collisions while ignoring whitespace-only font-bbox grazing on tall math symbols).
                ocy = (orr.y0 + orr.y1) / 2
                if abs(tcy - ocy) >= min(tr.height, orr.height) * 0.30:
                    if display is None:
                        display = target.get_displaylist(annots=False)
                    clip = inter & target.rect
                    if clip.width >= 1.0 and clip.height >= 1.0:
                        pix = display.get_pixmap(matrix=pdf.Matrix(2, 2), clip=clip, colorspace=pdf.csGRAY, alpha=False)
                        if pix.samples and pix.height >= 2 and pix.width >= 1:
                            if min(pix.samples) >= 245:
                                continue
                            # For vertically distinct lines (one line above another), ignore empty metric-box grazing
                            # (e.g. CMSY10 '∼'/'≪' or MTSY '{' oversized ascender/descender boxes) where either edge
                            # band has no ink or a >=2pt pure-white horizontal strip cleanly separates upper & lower ink.
                            w, h = pix.width, pix.height
                            row_dark = [min(pix.samples[y * w : (y + 1) * w]) < 220 for y in range(h)]
                            if not any(row_dark):
                                continue
                            # Apply top/bottom edge-band check only for staggered line grazing (neither box vertically contained in the other).
                            v_contained = (
                                (orr.y0 <= tr.y0 + 0.5 and tr.y1 <= orr.y1 + 0.5)
                                or (tr.y0 <= orr.y0 + 0.5 and orr.y1 <= tr.y1 + 0.5)
                            )
                            if not v_contained:
                                band = max(1, min(3, h // 4))
                                if not (any(row_dark[:band]) and any(row_dark[h - band :])):
                                    continue
                            first_dark = row_dark.index(True)
                            last_dark = h - 1 - row_dark[::-1].index(True)
                            max_white_run = 0
                            cur_white = 0
                            for d_flag in row_dark[first_dark : last_dark + 1]:
                                if d_flag:
                                    cur_white = 0
                                else:
                                    cur_white += 1
                                    if cur_white > max_white_run:
                                        max_white_run = cur_white
                            if max_white_run >= 4:
                                continue
                hits.append(f'{tf}:{tt[:20]} ∩ {of}:{ot[:20]} @ {[round(v,1) for v in inter]}')
                if len(hits) >= 5:
                    return hits
    return hits


def _detect_redaction_glyph_loss(target, original, *, white_rects=None):
    """Detect wide-gap CJK-only lines (redacted Latin spans) and white-occluded translated text."""
    orig_fonts = _page_font_names(original)
    all_spans = []
    rows = []
    trans_rects = []
    for b in target.get_text('dict', flags=pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES)['blocks']:
        if b.get('type') != 0:
            continue
        for ln in b.get('lines', ()):
            for s in ln.get('spans', ()):
                txt = s.get('text', '').strip()
                if not txt:
                    continue
                r = pdf.Rect(s['bbox'])
                if r.is_empty:
                    continue
                all_spans.append(r)
                font = s['font']
                is_cjk_only = bool(re.fullmatch(r'[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]+', txt))
                is_trans = font not in orig_fonts or any(k in font for k in ('SourceHan', 'NotoSerif', 'NotoSans'))
                if is_trans and r.width >= 8 and r.height >= 5:
                    trans_rects.append((r, txt))
                placed = False
                for row in rows:
                    if abs(row[0][0].y1 - r.y1) <= 2.2 and abs(row[0][0].y0 - r.y0) <= 3.0:
                        row.append((r, font, txt, is_cjk_only))
                        placed = True
                        break
                if not placed:
                    rows.append([(r, font, txt, is_cjk_only)])
    issues = []
    display = None
    for row in rows:
        row.sort(key=lambda t: t[0].x0)
        if len(row) >= 4 and all(t[3] for t in row):
            empty_gaps = []
            for k in range(len(row) - 1):
                gx0, gx1 = row[k][0].x1, row[k + 1][0].x0
                if gx1 - gx0 < 18.0:
                    continue
                gy0 = min(row[k][0].y0, row[k + 1][0].y0)
                gy1 = max(row[k][0].y1, row[k + 1][0].y1)
                gap_rect = pdf.Rect(gx0 + 1.0, gy0, gx1 - 1.0, gy1)
                # Only count as a void if NO other span (Latin/digits/formula) occupies this gap.
                if any(not (gap_rect & sr).is_empty for sr in all_spans):
                    continue
                if display is None:
                    display = target.get_displaylist(annots=False)
                pix = display.get_pixmap(matrix=pdf.Matrix(2, 2), clip=gap_rect & target.rect, colorspace=pdf.csGRAY, alpha=False)
                if pix.samples and min(pix.samples) >= 248:
                    empty_gaps.append(round(gx1 - gx0, 1))
            if len(empty_gaps) >= 3:
                sample = ' | '.join(t[2] for t in row[:6])
                issues.append(('silent-glyph-loss', f'疑似红线削空英文/年份行：{sample}（空洞={empty_gaps[:4]}pt）'))
    # Spot-check actual rendered ink on translated spans near white-fill rectangles (whiteout occlusion)
    if white_rects is None:
        white_rects = _white_rects(target)
    large_white_rects = [wr for wr in white_rects if wr.get_area() >= 400]
    if large_white_rects and trans_rects:
        near = [(r, t) for r, t in trans_rects if any(not (r & wr).is_empty and (r & wr).get_area() / r.get_area() >= 0.35 for wr in large_white_rects)]
        if near:
            if display is None:
                display = target.get_displaylist(annots=False)
            for r, t in near[:12]:
                pix = display.get_pixmap(matrix=pdf.Matrix(2, 2), clip=r & target.rect, colorspace=pdf.csGRAY, alpha=False)
                if pix.samples and min(pix.samples) >= 248:
                    issues.append(('whiteout-occluded-text', f'译文字形被白框遮盖无墨迹：{t[:24]!r} @ {[round(v,1) for v in r]}'))
                    break
    return issues


def _rect_union_area(boxes):
    """Sweep vertical strips, merging active y intervals once per strip."""
    events = []
    for x0, y0, x1, y1 in boxes:
        if x1 > x0 and y1 > y0:
            events.extend(((x0, 1, (y0, y1)), (x1, -1, (y0, y1))))
    active = Counter()
    area = previous = 0.0
    for x, change, interval in sorted(events):
        if x > previous and active:
            end = float('-inf')
            covered = 0.0
            for lo, hi in sorted(active):
                covered += max(0, hi - max(lo, end))
                end = max(end, hi)
            area += covered * (x - previous)
        active[interval] += change
        if not active[interval]:
            del active[interval]
        previous = x
    return area


def _audit_untranslated(source, issues, markers, flag, selected, report=None):
    metrics = dict(pages_union_ge_5pct=0, pages_union_ge_10pct=0, total_untranslated_union_pages=0,
                   reading_interruptions_total=0, fragmented_pages=0)
    if not issues.is_file():
        if isinstance(report, dict) and not report.get('untranslated_regions'):
            return metrics
        # A copied reading edition need not include the worker's issue log.
        return dict.fromkeys(metrics)
    boxes = defaultdict(list)
    with pdf.open(source) as original:
        for raw in issues.read_text('utf-8-sig').splitlines():
            if not raw.strip():
                continue
            row = json.loads(raw)
            pno = row.get('page', 0)
            if row.get('status', 'untranslated') != 'untranslated' or (selected and pno and pno not in selected):
                continue
            markers.discard((pno, row.get('id', '')))
            box = row.get('box')
            area_pct = 0.0
            if isinstance(box, list) and len(box) == 4 and 1 <= pno <= len(original):
                page = original[pno-1]
                rect = pdf.Rect(box).normalize()
                if row.get('coordinates') == 'bottom-left':
                    rect = rect * page.transformation_matrix * page.rotation_matrix
                rect &= page.rect
                if not rect.is_empty:
                    boxes[pno].append(tuple(rect))
                    area_pct = rect.get_area() / page.rect.get_area() * 100
            sev = 'fail' if area_pct >= 5.0 else 'hold'
            flag('large-untranslated-area' if sev == 'fail' else 'worker-retained',
                 pno, f"{row.get('id','')} (area={area_pct:.1f}%) {row.get('reason','未记录原因')}", sev)
        for pno, regions in sorted(boxes.items()):
            pct = 100 * _rect_union_area(regions) / original[pno-1].rect.get_area()
            metrics['reading_interruptions_total'] += len(regions)
            metrics['fragmented_pages'] += len(regions) >= 5
            metrics['total_untranslated_union_pages'] += 1
            metrics['pages_union_ge_10pct'] += pct >= 10
            if pct >= 5:
                metrics['pages_union_ge_5pct'] += 1
                flag('page-untranslated-union', pno, f'{len(regions)} 处未翻译框，并集占页面 {pct:.2f}%')
    return metrics


_RATIO = re.compile(
    r'(?<![A-Za-z])([A-Za-z])\s*[/／]\s*\1'
    r'(\s*_\s*\{?[A-Za-z0-9]+\}?|[A-Za-z0-9₀-₉]+|[&]|[ \t]+[A-Z](?![A-Za-z]))?'
    r'(?![A-Za-z0-9_₀-₉])')
_GLUED_EXPONENT = re.compile(r'[A-Za-z]\^[+-]?[0-9]{2,}[A-Za-z](?![A-Za-z])')


def _scientific_issues(source, target):
    """Compare corresponding blocks, keeping legitimate bare ratios in the source."""
    original = Counter(_RATIO.findall(source))
    translated = Counter(_RATIO.findall(target))
    for (letter, suffix), count in translated.items():
        if suffix or count <= original[letter, '']:
            continue
        marked = [s for (v, s) in original if v == letter and s]
        # Hidden OCR sometimes reads a subscript as '&'. Require a second
        # occurrence with a legible suffix in this same translated block.
        if marked and (any(s != '&' for s in marked) or
                       any(v == letter and s and s != '&' for v, s in translated)):
            ratio = f'{letter}/{letter}'
            yield 'translated-formula-corrupted', f'{ratio}{marked[0]} → {ratio}，译文分母疑似丢失下标'
    for token in (Counter(_GLUED_EXPONENT.findall(target)) - Counter(_GLUED_EXPONENT.findall(source))):
        yield 'translated-superscript-ambiguous', f'译文指数与下一项数字可能粘连：{token}'


def _audit_scientific_blocks(original, sheet, panel):
    source_blocks = original.get_text('blocks')
    for block in sheet.get_text('blocks', clip=panel):
        text = block[4]
        if block[6] or not ('^' in text or '/' in text or '／' in text):
            continue
        box = pdf.Rect(block[:4]) - (panel.x0, panel.y0, panel.x0, panel.y0)
        nearby = ' '.join(b[4] for b in source_blocks if not b[6] and box.intersects(pdf.Rect(b[:4])))
        for rule, evidence in _scientific_issues(nearby, text):
            yield rule, f'{evidence} @ {[round(v, 1) for v in box]}'


def _is_scan_page(original):
    return (any((pdf.Rect(img['bbox']) & original.rect).get_area() >= original.rect.get_area() * .6
                for img in original.get_image_info())
            or any(s['type'] == 3 or s.get('opacity', 1) == 0 for s in original.get_texttrace()))


def _scan_ink_collisions(original, sheet, panel):
    """Separate newly drawn text from surviving scan ink in the saved right panel."""
    if not _is_scan_page(original):
        return
    import cv2
    import numpy as np

    spans = [s for b in sheet.get_text('dict', flags=0, clip=panel)['blocks']
             for line in b.get('lines', ()) for s in line['spans']
             if s.get('char_flags', 16) & 24 and s['text'].strip() and '未翻译' not in s['text']]
    if not spans:
        return

    offset = (panel.x0, panel.y0) * 2

    def gray(page, clip, scale):
        pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), clip=clip, colorspace=pdf.csGRAY, annots=False)
        return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)

    def masks(probe_page, clip, scale, *, remove_specks=False):
        source = gray(original, clip - offset, scale)
        final = gray(sheet, clip, scale)
        background = gray(probe_page, clip, scale)
        if source.shape != final.shape:
            source = cv2.resize(source, (final.shape[1], final.shape[0]))
        retained = (source < 180) & (background < 180) & (final < 180)
        if remove_specks:
            # Ignore isolated scan dust smaller than half a square point.
            _, labels, stats, _ = cv2.connectedComponentsWithStats(retained.astype(np.uint8))
            retained &= stats[labels, cv2.CC_STAT_AREA] >= .5 * scale**2
        new_ink = (final < 180) & (cv2.subtract(background, final) > 55) & (source > 190)
        # Black strokes hide the exact crossing. Test contact at its edges.
        neighbors = cv2.dilate(retained.astype(np.uint8), np.ones((3, 3), np.uint8))
        return new_ink & (neighbors > 0), retained & (background < 96)

    # Remove text only in a disposable copy. This keeps white erasures, image
    # masks and vector artwork, even when both sets of ink are nearly black.
    with pdf.open() as probe:
        probe.insert_pdf(sheet.parent, from_page=sheet.number, to_page=sheet.number, links=False, annots=False)
        page = probe[0]
        page.add_redact_annot(panel, fill=False, cross_out=False)
        page.apply_redactions(images=0, graphics=0, text=0)
        contact, dark = masks(page, panel, 2)
        x, y = int(panel.x0 * 2), int(panel.y0 * 2)
        for span in spans:
            box = pdf.Rect(span['bbox']) & panel
            if box.is_empty:
                continue
            x0, y0, x1, y1 = (box * pdf.Matrix(2, 2)).irect
            region = np.s_[y0-y:y1-y, x0-x:x1-x]
            location = f'{span["text"][:32]} @ {[round(v, 1) for v in box - offset]}'
            if (all(((span['color'] >> shift) & 255) < 96 for shift in (0, 8, 16))
                    and dark[region].mean() >= .85):
                # Black on solid black has no visible difference at the intersection.
                yield f'深色译文字形落在原图深色实底上：{location}'
            elif np.count_nonzero(contact[region]) >= 4:
                # Re-render only suspect spans to distinguish a thin white gap
                # between neighboring lines from actual ink touching.
                fine, _ = masks(page, box, 5, remove_specks=True)
                hits = np.count_nonzero(fine)
                if hits >= 4:
                    yield f'译文与原图保留墨迹接触 {hits} 像素：{location}'


def inspect(source, mono, dual, *, preserve_tables=False, selected=None, metrics=None):
    findings = []
    markers = set()
    report_path = mono.with_name('layout-report.json')
    layout_report = None
    if report_path.is_file():
        try:
            layout_report = json.loads(report_path.read_text(encoding='utf-8'))
        except Exception:
            layout_report = None
    is_scan_reflow_doc = isinstance(layout_report, dict) and layout_report.get('scan_mode') == 'reflow'
    page_kinds = layout_report.get('pages', {}) if isinstance(layout_report, dict) else {}
    def flag(rule, page, evidence, severity='fail'):
        findings.append(dict(rule=rule, page=page, evidence=evidence, severity=severity))

    with pdf.open(source) as a, pdf.open(mono) as b, pdf.open(dual) as c:
        if min(len(a), len(b), len(c)) == 0 or len(b) != len(c):
            flag('page-count', 0, f'原文 {len(a)}，单语 {len(b)}，双语 {len(c)}')
        order=list(range(1,len(a)+1)) if selected is None else list(selected)
        next_page=dict(zip(order,order[1:]+[None])); expected_page,expected_part=order[0],1
        expected_total = None
        previous_single=None
        words_cache = {}
        for k in range(min(len(b), len(c))):
            sheet, target = c[k], b[k]
            match = HEADER.fullmatch(sheet.get_text(clip=pdf.Rect(0, 0, sheet.rect.width, 25)).strip())
            if not match:
                flag('page-map', 0, f'双语第 {k+1} 页没有可识别的左右页标'); continue
            page, part, total = map(int, match.groups())
            if not (1 <= page <= len(a) and 1 <= part <= total):
                flag('page-map', 0, f'双语第 {k+1} 页标签越界'); continue
            if (page, part) != (expected_page, expected_part) or (part > 1 and total != expected_total):
                flag('page-map', page, f'双语第 {k+1} 页页序或续页编号不连续')
            expected_page, expected_part = (next_page.get(page), 1) if part == total else (page, part+1)
            expected_total = total
            original = a[page-1]
            orig_text = original.get_text()
            target_text = target.get_text()
            if total == 1 and (date_issue := acceptance_date_mismatch(orig_text, target_text)):
                flag('acceptance-date-changed', page, date_issue)
            if total == 1 and (issue := added_ellipsis(orig_text, target_text)):
                flag('added-ellipsis', page, issue)
            if total == 1 and (issue := confused_term(orig_text, target_text)):
                flag('confused-term', page, issue)
            if total == 1 and (issue := interrupted_probability(orig_text, target_text)):
                flag('interrupted-probability',page,issue)
            if total == 1:
                ambiguous=r'(?<![\d.])[,\.]0\.\d+\s*[%％]'
                if re.search(ambiguous,orig_text) and re.search(ambiguous,target_text):
                    flag('ambiguous-percent-operator',page,'比较符号可能被复制成点或逗号；须核对原始字形及译文','review')
            for marker in re.findall(r'未\s*翻\s*译\s*(P\s*\d+\s*-\s*[A-Z]\s*\d+)\b',target_text):
                markers.add((page, re.sub(r'\s+','',marker)))
            gap, header = 20, 26  # side-by-side contract in document_pdf.py
            if abs(sheet.rect.width-original.rect.width-gap-target.rect.width) > .1 or abs(sheet.rect.height-header-max(original.rect.height,target.rect.height)) > .1:
                flag('panel-geometry', page, '双语页与原文、译文实际尺寸不符'); continue
            for label, panel, panel_text, offset in [('原文',original,orig_text,0), ('译文',target,target_text,original.rect.width+gap)]:
                clip = pdf.Rect(offset,header,offset+panel.rect.width,header+panel.rect.height)
                if compact(panel_text) != compact(sheet.get_text(clip=clip)):
                    sev = 'fail' if (original.rotation or panel.rotation) else 'review'
                    flag('rotated-panel-clip' if sev == 'fail' else 'panel-copy',
                         page, f'双语第 {k+1} 页{label}侧与独立 PDF 复制结果不一致（rot={original.rotation}/{panel.rotation}）', sev)
                uris = Counter(link['uri'] for link in panel.get_links() if link.get('uri'))
                # A publisher's annotation bounds can be rounded to hundredths of a point.
                link_clip = clip + (-.01, -.01, .01, .01)
                sheet_uris = Counter(link['uri'] for link in sheet.get_links() if link.get('uri') and link_clip.contains(link['from']))
                for uri in (uris.keys() - sheet_uris.keys()):
                    flag('panel-link',page,f'{label}侧缺少链接：{uri}')
                pix = sheet.get_pixmap(matrix=pdf.Matrix(.55,.55),clip=clip,colorspace=pdf.csGRAY)
                if pix.samples.count(255) == pix.width*pix.height:
                    ref = panel.get_pixmap(matrix=pdf.Matrix(.55,.55),colorspace=pdf.csGRAY)
                    if ref.samples.count(255) != ref.width*ref.height:
                        flag('blank-panel',page,f'双语第 {k+1} 页{label}侧渲染为空白')
            right = pdf.Rect(original.rect.width + gap, header, sheet.rect.width, header + target.rect.height)
            for rule, evidence in _audit_scientific_blocks(original, sheet, right):
                flag(rule, page, evidence)
            if total == 1:
                try:
                    for evidence in _scan_ink_collisions(original, sheet, right):
                        flag('scan-ink-collision', page, evidence)
                except (RuntimeError, ValueError) as error:
                    flag('scan-ink-unverified', page, f'无法分离扫描页译文墨迹：{error}', 'hold')
                wrects = _white_rects(target)
                for ov in _detect_glyph_overlaps(original, target, white_rects=wrects):
                    flag('glyph-overlap', page, f'译文与原文字形强重叠：{ov}')
                for rule_name, ev in _detect_redaction_glyph_loss(target, original, white_rects=wrects):
                    flag(rule_name, page, ev)
            if total != 1:
                if part == 1: flag('split-page', page,'续页不能按原坐标逐格核对','review')
                continue
            if is_scan_reflow_doc and page_kinds.get(str(page), '') != 'digital':
                if not compact(orig_text) or not compact(target_text):
                    flag('no-copy-layer',page,'未提取到文字：需区分空页、图片和丢失文字层','review')
                continue
            if previous_single==(page-1,k-1):
                for hit in split_prose_review(a[page-2],original,c[k-1],sheet,words_cache=words_cache):
                    findings.append(dict(rule='cross-page-untranslated-word',severity='review',page=page-1,
                        evidence=f'原文完整词 {hit["word"]} 的两截分别留在相邻两张译文侧的中文行内',**hit))
            previous_single=(page,k)
            target_uris = {link.get('uri') for link in target.get_links()}
            for issue in compare(original,target,preserve_tables=preserve_tables):
                if issue['rule'] == 'missing-link-target' and issue['evidence'] in target_uris:
                    issue.update(rule='link-hotspot-count',severity='review')
                if issue.get('box') and issue['severity']=='review':
                    issue['target']=compact(_textbox_fast(target, pdf.Rect(issue['box']), words_cache))[:220]
                findings.append(dict(issue,page=page))
            blocks = original.get_text('blocks')
            if not compact(orig_text) or not compact(target_text):
                flag('no-copy-layer',page,'未提取到文字：需区分空页、图片和丢失文字层','review')
            for block in blocks:
                text = compact(block[4])
                if block[6] or not narrative(text): continue
                box = pdf.Rect(block[:4]); translated = compact(_textbox_fast(target, box, words_cache))
                if not translated or text in translated:
                    findings.append(dict(rule='prose-needs-review',page=page,box=list(box),evidence=text[:220],
                                         target=translated[:220],severity='review'))
        if (expected_page,expected_part) != (None,1):
            flag('page-map',0,'原始页或最后一页的续页未完整覆盖')
        pages = len(a)
    counts = _audit_untranslated(source, mono.with_name('未翻译问题.jsonl'), markers, flag, selected, report=layout_report)
    if metrics is not None:
        metrics.update(counts)
    for page, marker in sorted(markers):
        flag('visible-retained',page,marker+' 成品标注保留原文；不能据此判定保留原因','hold')
    return pages, findings


def _parse_pages_arg(spec):
    if not spec:
        return None
    out = []
    for part in str(spec).split(','):
        part = part.strip()
        if not part:
            continue
        if '-' in part:
            lo, hi = part.split('-', 1)
            out.extend(range(int(lo), int(hi) + 1))
        else:
            out.append(int(part))
    return out or None


def main(argv=None):
    import argparse
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    for extra in (root / 'src', Path(__file__).resolve().parent):
        if str(extra) not in sys.path:
            sys.path.insert(0, str(extra))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='Original source PDF')
    parser.add_argument('mono', type=Path, help='Translated mono PDF (*.译文.pdf)')
    parser.add_argument('dual', type=Path, help='Translated bilingual PDF (*.双语.pdf)')
    parser.add_argument('--preserve-tables', action='store_true', help='Audit with preserve_tables=True')
    parser.add_argument('--pages', default=None, help='Selected 1-based pages, e.g. 1-7 or 1,3,5')
    parser.add_argument('--json', type=Path, default=None, help='Optional JSON report output path')
    args = parser.parse_args(argv)
    metrics = {}
    pages, findings = inspect(
        args.source, args.mono, args.dual,
        metrics=metrics,
        preserve_tables=args.preserve_tables,
        selected=_parse_pages_arg(args.pages),
    )
    fails = [f for f in findings if f.get('severity', 'fail') == 'fail']
    holds = [f for f in findings if f.get('severity') == 'hold']
    reviews = [f for f in findings if f.get('severity') == 'review']
    summary = {
        **metrics,
        'pages': pages,
        'fail': len(fails),
        'hold': len(holds),
        'review': len(reviews),
        'fail_rules': dict(Counter(f.get('rule') for f in fails)),
        'hold_rules': dict(Counter(f.get('rule') for f in holds)),
        'review_rules': dict(Counter(f.get('rule') for f in reviews)),
        'fails': fails,
        'holds': holds,
        'reviews': reviews,
    }
    if args.json:
        args.json.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f"pages={pages} fail={len(fails)} {summary['fail_rules']} | hold={len(holds)} {summary['hold_rules']} | review={len(reviews)} {summary['review_rules']}")
    for f in fails[:25]:
        print(f"  [FAIL] p{f.get('page')} {f.get('rule')}: {str(f.get('evidence', ''))[:160]}")
    for h in holds[:15]:
        print(f"  [HOLD] p{h.get('page')} {h.get('rule')}: {str(h.get('evidence', ''))[:160]}")
    return 1 if fails else 0


if __name__ == '__main__':
    raise SystemExit(main())
