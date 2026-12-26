"""Restore external actions only when their visible target can be established."""
import re
import pymupdf as pdf


def _meaningful_overlap(a, b):
    inter = a & b
    if inter.is_empty:
        return False
    min_h = min(a.height, b.height)
    min_w = min(a.width, b.width)
    if min_h <= 0 or min_w <= 0:
        return False
    return inter.height > min_h * 0.25 and inter.width > min(2.0, min_w * 0.4)


def _pick_closest(candidates, expected, *, max_dx=None):
    if not candidates:
        return None
    ex, ey = (expected.x0 + expected.x1) / 2, (expected.y0 + expected.y1) / 2
    if max_dx is not None:
        candidates = [r for r in candidates if abs((r.x0 + r.x1) / 2 - ex) <= max_dx]
        if not candidates:
            return None
    if len(candidates) == 1:
        best = candidates[0]
        if abs((best.y0 + best.y1) / 2 - ey) > 140.0:
            return None
        return best
    ranked = sorted(
        candidates,
        key=lambda r: (abs((r.y0 + r.y1) / 2 - ey) + 0.5 * abs((r.x0 + r.x1) / 2 - ex)),
    )
    best = ranked[0]
    best_dy = abs((best.y0 + best.y1) / 2 - ey)
    if best_dy > 140.0:
        return None
    second = ranked[1]
    d1 = abs((best.y0 + best.y1) / 2 - ey) + 0.5 * abs((best.x0 + best.x1) / 2 - ex)
    d2 = abs((second.y0 + second.y1) / 2 - ey) + 0.5 * abs((second.x0 + second.x1) / 2 - ex)
    if d2 - d1 < 12.0:
        return None
    return best


def _translated_anchor_terms(src):
    """Map standard English academic cross-ref anchor labels to Chinese equivalents.

    Returns list of (term, kind) where kind is 'numbered', 'phrase', or 'acronym'.
    Longer prefixes ('附图') precede shorter ones ('图') so full labels bind cleanly.
    """
    s = src.strip().rstrip('.,;:)')
    terms = []
    m = re.fullmatch(r'(?:Fig(?:ure)?s?\.?)\s*(S?\d+[a-zA-Z]?)', s, re.I)
    if m:
        num = m[1]
        terms.extend([
            (f'附图 {num}', 'numbered'), (f'附图{num}', 'numbered'),
            (f'图 {num}', 'numbered'), (f'图{num}', 'numbered'),
            (f'Fig. {num}', 'numbered'),
        ])
    m = re.fullmatch(r'Tables?\s*(S?\d+[a-zA-Z]?)', s, re.I)
    if m:
        num = m[1]
        terms.extend([
            (f'附表 {num}', 'numbered'), (f'附表{num}', 'numbered'),
            (f'表 {num}', 'numbered'), (f'表{num}', 'numbered'),
        ])
    if re.search(r'\b(?:online\s+)?supplementary\s+(?:material|data|information|file)s?\b', s, re.I):
        terms.extend([
            ('在线补充材料', 'phrase'), ('补充材料', 'phrase'),
            ('补充数据', 'phrase'), ('补充信息', 'phrase'),
        ])
    if re.fullmatch(r'[A-Z]{3,8}', s):
        terms.append((s, 'acronym'))
    return terms


def _merge_search_rects(rects):
    """Merge adjacent same-line rects split across CJK/Latin font runs (e.g. '图' + 'S5' -> single rect)."""
    if len(rects) <= 1:
        return list(rects)
    merged = []
    for r in sorted(rects, key=lambda rc: (rc.x0, rc.y0)):
        hit_idx = None
        for idx, prev in enumerate(merged):
            same_line = abs(prev.y1 - r.y1) <= 4.0 and abs((prev.y0 + prev.y1) / 2 - (r.y0 + r.y1) / 2) <= 4.0
            if same_line and -2.0 <= r.x0 - prev.x1 <= 8.0:
                hit_idx = idx
                break
        if hit_idx is not None:
            merged[hit_idx] = merged[hit_idx] | r
        else:
            merged.append(r)
    return merged


def _valid_anchor_match(target, rect, term, kind, panel):
    """Verify word/number/case boundaries around a PyMuPDF search_for hit."""
    if kind == 'phrase':
        return True
    probe = pdf.Rect(max(panel.x0, rect.x0 - 8), rect.y0 - 1, min(panel.x1, rect.x1 + 8), rect.y1 + 1)
    around = ' '.join(target.get_textbox(probe).split())
    if kind == 'numbered':
        # Prevent '图 1' from matching prefix of '图 10' or '图 1a'.
        pat = re.escape(term).replace(r'\ ', r'\s*') + r'(?![0-9A-Za-z])'
        return bool(re.search(pat, around))
    if kind == 'acronym':
        # Require exact uppercase case match with ASCII word boundaries (never match 'in' inside 'protein').
        return bool(re.search(r'(?<![A-Za-z0-9])' + re.escape(term) + r'(?![A-Za-z0-9])', around))
    return True


def _text_lines(page):
    """整页的横排文字行：(行框, 去空白小写文字, 字符)。"""
    lines = []
    for block in page.get_text('rawdict', flags=pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES)['blocks']:
        for line in block.get('lines', ()):
            chars = [c for span in line['spans'] for c in span['chars'] if c['c'].strip()]
            if chars and abs(line['dir'][1]) < .01:
                lines.append((pdf.Rect(line['bbox']), ''.join(c['c'] for c in chars).casefold(), chars))
    return lines


class _PageText:
    """补链接时反复查找同一页文字，整页只解析一次；插入链接不改变文字。"""

    def __init__(self, page):
        self.page, self._search, self._box = page, None, None

    def search_for(self, text, clip):
        if self._search is None:
            self._search = self.page.get_textpage(flags=pdf.TEXTFLAGS_SEARCH)
        area = pdf.Rect(clip)+(-1, -1, 1, 1)
        return [r for r in self.page.search_for(text, textpage=self._search) if area.contains(r)]

    def get_textbox(self, rect):
        if self._box is None:
            self._box = self.page.get_textpage()
        return self.page.get_textbox(rect, textpage=self._box)


def _wrapped_match(lines, term, clip, existing):
    """锚文字被换行拆成上下两段时，返回这两段；找不到或不止一处时返回空。

    只认“上一行的行尾 + 下一行的行首”正好拼成锚文字的情况。
    """
    wanted = re.sub(r'\s+', '', term).casefold()
    lines = [line for line in lines if clip.contains((line[0].tl + line[0].br) / 2)]

    def area(chars):
        box = pdf.Rect(chars[0]['bbox'])
        for char in chars[1:]:
            box |= pdf.Rect(char['bbox'])
        return box

    pairs = []
    for top, head, upper in lines:
        for cut in range(1, len(wanted)):
            if not head.endswith(wanted[:cut]):
                continue
            first = area(upper[-cut:])
            rest = wanted[cut:]
            for low, tail, lower in lines:
                height = max(first.height, 1)
                if not (height * .5 < low.y0 - first.y0 < height * 2.2 and low.x0 < first.x0 and low.x1 > top.x0):
                    continue
                # “图 S1”不能认成“图 S10”的前半截。
                if not tail.startswith(rest) or re.match(r'[0-9a-z]{2}', tail[len(rest) - 1:]):
                    continue
                parts = [first, area(lower[:len(rest)])]
                if not any(_meaningful_overlap(l['from'], part) for l in existing for part in parts):
                    pairs.append(parts)
    return pairs[0] if len(pairs) == 1 else []


def _source_column(page, box):
    """链接所在正文段的左右边界；左栏可能偏宽、越过页面正中线。"""
    x, y = (box.x0+box.x1)/2, (box.y0+box.y1)/2
    for block in page.get_text('blocks', flags=pdf.TEXTFLAGS_BLOCKS & ~pdf.TEXT_PRESERVE_IMAGES):
        if block[0] <= x <= block[2] and block[1] <= y <= block[3]:
            return block[0], block[2]
    return None


def restore(source, target, offset=(0,0)):
    if source.rotation or target.rotation or source.cropbox.x0 or source.cropbox.y0:return 0
    dx,dy=offset;panel=source.rect+(dx,dy,dx,dy);existing=target.get_links()
    added=0;lines=None;words=_PageText(target);source_words=_PageText(source)
    for link in source.get_links():
        uri=link.get('uri','');box=pdf.Rect(link['from']) & source.rect
        if not re.match(r'^(?:https?://\S+|mailto:[^\s@]+@\S+)$',uri,re.I) or box.is_empty:continue
        region=box+(dx,dy,dx,dy);src=' '.join(source_words.get_textbox(box).split())
        src_compact=re.sub(r'\s+','',src);wrapped=[]
        # Identical native artwork or text at the same position: do not attach
        # links to unrelated translated text merely because a box overlaps it.
        if src and src==' '.join(words.get_textbox(region).split()):
            a=source.get_pixmap(matrix=pdf.Matrix(2,2).pretranslate(dx,dy),clip=box);b=target.get_pixmap(matrix=pdf.Matrix(2,2),clip=region)
            same=(a.width,a.height,a.samples)==(b.width,b.height,b.samples)
        elif not src:
            a=source.get_pixmap(matrix=pdf.Matrix(2,2).pretranslate(dx,dy),clip=box,colorspace=pdf.csGRAY,alpha=False)
            b=target.get_pixmap(matrix=pdf.Matrix(2,2),clip=region,colorspace=pdf.csGRAY,alpha=False)
            same=bool(a.samples) and min(a.samples)<250 and (a.width,a.height,a.samples)==(b.width,b.height,b.samples)
        else:same=False
        if not same:
            # First try exact literal URL / DOI / email / Elsevier refhub search so
            # relocated bottom-margin footnote URLs or emails bind to their true new
            # coordinates rather than falling back to stale source positions.
            term=re.sub(r'^(?:https?://|mailto:)','',uri,flags=re.I)
            found=[]
            if len(term)>=6 and (uri.lower().startswith('mailto:') or '.' in term):
                # Prefer the complete visible URL; matching only the host and path
                # leaves the scheme drawn in the PDF but outside the clickable area.
                terms=[uri,term] if not uri.lower().startswith('mailto:') else [term]
                if uri.endswith('/'):
                    terms.extend([uri.rstrip('/'), term.rstrip('/')])
                if re.match(r'^doi\.org/10\.\d{4,9}/',term,re.I):terms.append(term.split('/',1)[1])
                if re.fullmatch(r'www\.[\w.-]+/?',term,re.I):terms.append(term[4:].rstrip('/'))
                for literal in terms:
                    lit_compact=re.sub(r'\s+','',literal)
                    if lit_compact.casefold() not in src_compact.casefold():continue
                    matches=words.search_for(literal,clip=panel)
                    unlinked=[m for m in matches if not any(l.get('uri')==uri and _meaningful_overlap(l['from'],m) for l in existing)]
                    if len(unlinked)==1:
                        found=unlinked;break
                    if len(unlinked)>1:
                        picked=_pick_closest(unlinked,region)
                        if picked is not None:
                            found=[picked];break
                    if len(matches)==1:
                        found=matches;break
                    if lines is None:lines=_text_lines(target)
                    wrapped=_wrapped_match(lines,literal,panel,existing)
                    if wrapped:break
                if not found and re.match(r'^https?://refhub\.elsevier\.com/[^/]+/sref\d+$',uri,re.I):
                    author=re.match(r'^(.{8,170}?\((?:19|20)\d{2}[a-z]?\))',src)
                    if author and re.match(r'^[A-ZÀ-Ž]',author[1]) and ',' in author[1]:
                        found=words.search_for(author[1],clip=panel)
            if not found and not wrapped and src:
                # Localized prose cross-reference anchor (e.g. "Fig. S1" -> "附图 S1" / "图 S1",
                # "online supplementary material" -> "在线补充材料") within bounded vertical & horizontal range.
                is_wide_caption = (region.x0 < panel.x0 + panel.width * 0.45 and region.x1 > panel.x0 + panel.width * 0.55)
                if is_wide_caption or region.width >= panel.width * 0.45:
                    band_x0, band_x1 = panel.x0, panel.x1
                    dx_limit = panel.width
                else:
                    mid_x = panel.x0 + panel.width * 0.5
                    # Stay in the same half-page column by default
                    if (region.x0 + region.x1) / 2 <= mid_x:
                        band_x0, band_x1 = panel.x0, mid_x + 30.0
                    else:
                        band_x0, band_x1 = mid_x - 30.0, panel.x1
                    dx_limit = panel.width * 0.48
                    column = _source_column(source, box)
                    if (column and column[0]+dx < mid_x-30 and column[1]+dx > mid_x
                            and column[1]-column[0] < panel.width*.6):
                        band_x0, band_x1 = max(panel.x0, column[0]+dx-10), min(panel.x1, column[1]+dx+10)
                local_band = (pdf.Rect(
                    band_x0,
                    max(panel.y0, region.y0 - 110),
                    band_x1,
                    min(panel.y1, region.y1 + 110),
                ) & panel)
                anchor_terms = _translated_anchor_terms(src)
                # Pass 1: try ALL candidate terms within the column-bounded local_band without mutating dx_limit.
                for anchor_term, anchor_kind in anchor_terms:
                    raw_matches = _merge_search_rects(words.search_for(anchor_term, clip=local_band))
                    valid_matches = [
                        m for m in raw_matches
                        if _valid_anchor_match(words, m, anchor_term, anchor_kind, panel)
                    ]
                    unlinked = [m for m in valid_matches if not any(_meaningful_overlap(l['from'], m) for l in existing)]
                    picked = _pick_closest(unlinked, region, max_dx=dx_limit)
                    if picked is not None:
                        found = [picked]; break
                # Pass 2: if no term matched in the same column, symmetrically retry a narrow full-width caption strip
                # ONLY for numbered anchors (e.g. full-width figure caption where Fig. S1 shifted across the page center).
                if not found and (band_x0 > panel.x0 or band_x1 < panel.x1):
                    wide_band = pdf.Rect(panel.x0, max(panel.y0, region.y0 - 45), panel.x1, min(panel.y1, region.y1 + 45)) & panel
                    for anchor_term, anchor_kind in anchor_terms:
                        if anchor_kind != 'numbered':
                            continue
                        raw_matches = _merge_search_rects(words.search_for(anchor_term, clip=wide_band))
                        valid_matches = [
                            m for m in raw_matches
                            if _valid_anchor_match(words, m, anchor_term, anchor_kind, panel)
                        ]
                        unlinked = [m for m in valid_matches if not any(_meaningful_overlap(l['from'], m) for l in existing)]
                        if len(unlinked) == 1:
                            found = unlinked; break
                if not found and anchor_terms:
                    if lines is None:
                        lines = _text_lines(target)
                    for anchor_term, _ in anchor_terms:
                        wrapped = _wrapped_match(lines, anchor_term, local_band, existing)
                        if wrapped:
                            break
            if len(found)==1:
                region=found[0]
            elif wrapped:
                pass
            else:
                # Fallback ONLY for fixed-position publisher badges (CrossMark) or
                # non-URL journal masthead/footer labels in the extreme page margin.
                uri_low = uri.lower()
                is_badge = 'crossmark.crossref.org' in uri_low
                is_margin_label = (
                    bool(src) and len(src) <= 60
                    and box.height <= 16.0
                    and (box.y0 >= source.rect.height * 0.93 or box.y1 <= source.rect.height * 0.06)
                    and not uri_low.startswith('mailto:')
                    and 'doi.org/' not in uri_low
                    and 'refhub.elsevier.com' not in uri_low
                    and 'http' not in src.lower()
                    and '@' not in src
                )
                if is_margin_label and words.get_textbox(region).strip():
                    pass
                elif is_badge:
                    b = target.get_pixmap(matrix=pdf.Matrix(2,2), clip=region, colorspace=pdf.csGRAY, alpha=False)
                    if not (b.samples and min(b.samples) < 245):
                        continue
                else:
                    continue
        for region in wrapped or [region]:
            if any(_meaningful_overlap(region, l['from']) and l.get('uri')!=uri for l in existing):continue
            if any(l.get('uri')==uri and _meaningful_overlap(l['from'], region) for l in existing):continue
            record={'kind':pdf.LINK_URI,'from':region,'uri':uri};target.insert_link(record);existing.append(record);added+=1
    return added
