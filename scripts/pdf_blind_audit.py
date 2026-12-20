"""Inspect delivered side-by-side PDFs independently of worker paragraph detection."""
from collections import Counter
import json
import re

import pymupdf as pdf

from check_pdf_sample import compare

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


def split_prose_review(before, after, first_sheet, next_sheet):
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
        text=sheet.get_textbox(((box+(-7,-6,7,6)) & source.rect)+off)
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


def _detect_glyph_overlaps(original, target):
    """Detect translated-vs-original and duplicate-glyph strong visible bbox collisions (>=45%)."""
    orig_fonts = _page_font_names(original)
    white_rects = [
        dr['rect'] for dr in target.get_drawings()
        if dr.get('fill') and all(c >= 0.98 for c in dr['fill']) and dr['rect'].get_area() >= 100
    ]
    trans_spans, orig_spans = [], []
    for b in target.get_text('dict', flags=0)['blocks']:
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
    for tr, tf, tt in trans_spans:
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
                hits.append(f'{tf}:{tt[:20]} ∩ {of}:{ot[:20]} @ {[round(v,1) for v in inter]}')
                if len(hits) >= 5:
                    return hits
    return hits


def _detect_redaction_glyph_loss(target, original):
    """Detect wide-gap CJK-only lines (redacted Latin spans) and white-occluded translated text."""
    orig_fonts = _page_font_names(original)
    all_spans = []
    rows = []
    trans_rects = []
    for b in target.get_text('dict', flags=0)['blocks']:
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
    white_rects = [
        dr['rect'] for dr in target.get_drawings()
        if dr.get('fill') and all(c >= 0.98 for c in dr['fill']) and dr['rect'].get_area() >= 400
    ]
    if white_rects and trans_rects:
        near = [(r, t) for r, t in trans_rects if any(not (r & wr).is_empty and (r & wr).get_area() / r.get_area() >= 0.35 for wr in white_rects)]
        if near:
            if display is None:
                display = target.get_displaylist(annots=False)
            for r, t in near[:12]:
                pix = display.get_pixmap(matrix=pdf.Matrix(2, 2), clip=r & target.rect, colorspace=pdf.csGRAY, alpha=False)
                if pix.samples and min(pix.samples) >= 248:
                    issues.append(('whiteout-occluded-text', f'译文字形被白框遮盖无墨迹：{t[:24]!r} @ {[round(v,1) for v in r]}'))
                    break
    return issues


def inspect(source, mono, dual, *, preserve_tables=False, selected=None):
    findings = []
    markers = set()
    def flag(rule, page, evidence, severity='fail'):
        findings.append(dict(rule=rule, page=page, evidence=evidence, severity=severity))

    with pdf.open(source) as a, pdf.open(mono) as b, pdf.open(dual) as c:
        if min(len(a), len(b), len(c)) == 0 or len(b) != len(c):
            flag('page-count', 0, f'原文 {len(a)}，单语 {len(b)}，双语 {len(c)}')
        order=list(range(1,len(a)+1)) if selected is None else list(selected)
        next_page=dict(zip(order,order[1:]+[None])); expected_page,expected_part=order[0],1
        expected_total = None
        previous_single=None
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
            if total == 1 and (date_issue := acceptance_date_mismatch(original.get_text(), target.get_text())):
                flag('acceptance-date-changed', page, date_issue)
            if total == 1 and (issue := interrupted_probability(original.get_text(),target.get_text())):
                flag('interrupted-probability',page,issue)
            if total == 1:
                ambiguous=r'(?<![\d.])[,\.]0\.\d+\s*[%％]'
                if re.search(ambiguous,original.get_text()) and re.search(ambiguous,target.get_text()):
                    flag('ambiguous-percent-operator',page,'比较符号可能被复制成点或逗号；须核对原始字形及译文','review')
            for marker in re.findall(r'未\s*翻\s*译\s*(P\s*\d+\s*-\s*[A-Z]\s*\d+)\b',target.get_text()):
                markers.add((page, re.sub(r'\s+','',marker)))
            gap, header = 20, 26  # side-by-side contract in document_pdf.py
            if abs(sheet.rect.width-original.rect.width-gap-target.rect.width) > .1 or abs(sheet.rect.height-header-max(original.rect.height,target.rect.height)) > .1:
                flag('panel-geometry', page, '双语页与原文、译文实际尺寸不符'); continue
            for label, panel, offset in [('原文',original,0), ('译文',target,original.rect.width+gap)]:
                clip = pdf.Rect(offset,header,offset+panel.rect.width,header+panel.rect.height)
                if compact(panel.get_text()) != compact(sheet.get_text(clip=clip)):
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
            if total == 1:
                for ov in _detect_glyph_overlaps(original, target):
                    flag('glyph-overlap', page, f'译文与原文字形强重叠：{ov}')
                for rule_name, ev in _detect_redaction_glyph_loss(target, original):
                    flag(rule_name, page, ev)
            if total != 1:
                if part == 1: flag('split-page', page,'续页不能按原坐标逐格核对','review')
                continue
            if previous_single==(page-1,k-1):
                for hit in split_prose_review(a[page-2],original,c[k-1],sheet):
                    findings.append(dict(rule='cross-page-untranslated-word',severity='review',page=page-1,
                        evidence=f'原文完整词 {hit["word"]} 的两截分别留在相邻两张译文侧的中文行内',**hit))
            previous_single=(page,k)
            target_uris = {link.get('uri') for link in target.get_links()}
            for issue in compare(original,target,preserve_tables=preserve_tables):
                if issue['rule'] == 'missing-link-target' and issue['evidence'] in target_uris:
                    issue.update(rule='link-hotspot-count',severity='review')
                if issue.get('box') and issue['severity']=='review':
                    issue['target']=compact(target.get_textbox(pdf.Rect(issue['box'])))[:220]
                findings.append(dict(issue,page=page))
            blocks = original.get_text('blocks')
            if not compact(original.get_text()) or not compact(target.get_text()):
                flag('no-copy-layer',page,'未提取到文字：需区分空页、图片和丢失文字层','review')
            for block in blocks:
                text = compact(block[4])
                if block[6] or not narrative(text): continue
                box = pdf.Rect(block[:4]); translated = compact(target.get_textbox(box))
                if not translated or text in translated:
                    findings.append(dict(rule='prose-needs-review',page=page,box=list(box),evidence=text[:220],
                                         target=translated[:220],severity='review'))
        if (expected_page,expected_part) != (None,1):
            flag('page-map',0,'原始页或最后一页的续页未完整覆盖')
        pages = len(a)
    # A copied reading edition may not include the job sidecar. Do not invent a zero count.
    issues = mono.with_name('未翻译问题.jsonl')
    if issues.is_file():
        with pdf.open(source) as orig_for_area:
            page_areas = {p.number + 1: max(1.0, p.rect.get_area()) for p in orig_for_area}
        for raw in issues.read_text('utf-8-sig').splitlines():
            if raw.strip():
                row = json.loads(raw)
                pno = row.get('page', 0)
                markers.discard((pno, row.get('id', '')))
                box = row.get('box')
                area_pct = 0.0
                if isinstance(box, (list, tuple)) and len(box) == 4 and pno in page_areas:
                    area_pct = abs(box[2] - box[0]) * abs(box[3] - box[1]) / page_areas[pno] * 100.0
                sev = 'fail' if area_pct >= 5.0 else 'hold'
                flag('large-untranslated-area' if sev == 'fail' else 'worker-retained',
                     pno, f"{row.get('id','')} (area={area_pct:.1f}%) {row.get('reason','未记录原因')}", sev)
    for page, marker in sorted(markers):
        flag('visible-retained',page,marker+' 成品标注保留原文；不能据此判定保留原因','hold')
    return pages, findings
