"""Source-grounded author, affiliation and copyright layout, in page coordinates."""
from __future__ import annotations

import re
from statistics import median


def plan_frontmatter(page):
    import pymupdf as fitz
    lines = [dict(text="".join(s["text"] for s in line["spans"]), box=line["bbox"], spans=line["spans"])
             for block in page.get_text("dict", flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)["blocks"]
             for line in block.get("lines", [])]
    if page.rotation or page.cropbox.x0 or page.cropbox.y0:
        return []
    body = [fitz.Rect(l["box"]) for l in lines if page.rect.height*.25 < l["box"][1] < page.rect.height*.85
            and len(l["text"]) > 45]
    if not body:
        return []
    left, right = min(b.x0 for b in body), max(b.x1 for b in body)
    center = (left+right)/2
    affiliations = [l for l in lines if l["box"][1] < page.rect.height*.27
                    and re.match(r"^[1-9]\s*[A-Za-z]", l["text"])
                    and re.search(r"\b(Department|Institute|University|Laborator|School|Center|Centre)", l["text"].lstrip('0123456789 '), re.I)]
    affiliations.sort(key=lambda l:l['box'][1])
    groups=[]
    if len(affiliations)>=2:
        nums=[int(re.match(r'\d+',l['text'])[0]) for l in affiliations]
        aligned=all(abs(l['box'][0]-affiliations[0]['box'][0])<3 for l in affiliations)
        centered=all(abs((l['box'][0]+l['box'][2])/2-center)<8 for l in affiliations)
        if nums==list(range(1,len(nums)+1)) and (aligned or centered):
            ordered=sorted(lines,key=lambda l:l['box'][1]); starts=[ordered.index(l) for l in affiliations]
            for i,k in enumerate(starts):
                group=dict(ordered[k]);end=starts[i+1] if i+1<len(starts) else len(ordered)
                size=max(s['size'] for s in ordered[k]['spans'])
                for row in ordered[k+1:end]:
                    rect=fitz.Rect(row['box']);prev=fitz.Rect(group['box']);height=fitz.Rect(ordered[k]['box']).height
                    # 居中排版的续行与上一行中心对齐，左边并不对齐。
                    same_center=centered and abs((rect.x0+rect.x1)/2-(prev.x0+prev.x1)/2)<3
                    # 地址可以用门牌号开头；单位编号紧贴单位名，且会命中单位关键词。
                    street=(group['text'].rstrip().endswith(',') and re.match(r'^\d+[A-Za-z]?\s+[A-Z]',row['text'])
                            and not any(row['text'] == l['text'] for l in affiliations))
                    same_size=abs(max(s['size'] for s in row['spans'])-size)<=.5
                    if (not -1.5<=rect.y0-prev.y1<=height*.65 or (abs(rect.x0-prev.x0)>3 and not same_center)
                            or (re.match(r'^[*#\d]|https?://',row['text']) and not street) or '@' in row['text']
                            or (abs(rect.height-height)>2 and not same_size) or (i+1==len(starts) and not group['text'].rstrip().endswith((',', ' of',' and')))):
                        if i+1<len(starts):groups=[];break
                        break
                    group=dict(text=group['text']+' '+row['text'],box=list(prev|rect),spans=group['spans']+row['spans'])
                else:
                    groups.append(group);continue
                if i+1<len(starts):break
                groups.append(group)
    affiliations=groups
    plans = []
    if len(affiliations) >= 2:
        first = min(l["box"][1] for l in affiliations)
        authors = [l for l in lines if 0 < first-l["box"][3] < 25 and l["text"].count(",") >= 1
                   and any(s["flags"] & 1 for s in l["spans"])
                   and abs((l["box"][0]+l["box"][2])/2-center) < 8]
        if len(authors) == 1:
            l = authors[0]
            plans.append(dict(kind="authors", box=[left, l["box"][1]-1, right, l["box"][3]+1], lines=[l]))
        top, bottom = min(l["box"][1] for l in affiliations), max(l["box"][3] for l in affiliations)
        # 下一行的边框可能与单位末行略有重叠（如收稿日期），按行中心判断先后。
        next_y = min((l["box"][1] for l in lines if (l["box"][1]+l["box"][3])/2 > bottom+1), default=bottom+5)
        prev_y=max((l['box'][3] for l in lines if l['box'][3]<top),default=top-2)
        plans.append(dict(kind="affiliations", box=[left, max(top-1,(prev_y+top)/2), right, min((next_y+bottom)/2,bottom+5)],
                          lines=sorted(affiliations, key=lambda l:l["box"][1])))
    if page.number == 0 and not any(p["kind"] == "authors" for p in plans):
        orcid_boxes = []
        for l in page.get_links():
            if l.get("kind") != fitz.LINK_URI or "orcid.org/" not in (l.get("uri") or "").lower():
                continue
            b = fitz.Rect(l["from"]) & page.rect
            if not b.is_empty and b.y1 < page.rect.height * 0.50:
                orcid_boxes.append(b)
        if orcid_boxes:
            y_lo = min(b.y0 for b in orcid_boxes) - 3.0
            y_hi = max(b.y1 for b in orcid_boxes) + 3.0
            band_lines = [
                l for l in lines
                if y_lo < (l["box"][1]+l["box"][3])/2 < y_hi and l["text"].strip()
            ]
            # Symmetrically partition band_lines into horizontal column clusters
            # separated by >= 18pt horizontal gaps, then keep ONLY the cluster(s)
            # whose horizontal span overlaps the ORCID icons (prevents swallowing
            # left-margin dates OR right-column body prose on two-column pages).
            x_intervals = sorted((l["box"][0], l["box"][2]) for l in band_lines)
            clusters: list[list[float]] = []
            for x0, x1 in x_intervals:
                if clusters and x0 - clusters[-1][1] < 18.0:
                    clusters[-1][1] = max(clusters[-1][1], x1)
                else:
                    clusters.append([x0, x1])
            active_clusters = [
                c for c in clusters
                if any(b.x1 >= c[0] - 2.0 and b.x0 <= c[1] + 2.0 for b in orcid_boxes)
            ]
            if len(active_clusters) == 1:
                c_left, c_right = active_clusters[0]
                author_lines = [
                    l for l in band_lines
                    if l["box"][0] >= c_left - 1.0 and l["box"][2] <= c_right + 1.0
                ]
                # 只有一个图标时证据较弱，整行必须只含人名、标号和连接词。
                names = " ".join(l["text"] for l in author_lines)
                if len(orcid_boxes) < 2 and not re.fullmatch(
                        r"(?:(?:and|de|van|von|der|den|la|el|di|da|&|[A-Z][\w.'’\-]*|[\d*†‡§¶]+)(?:[\s,;]+|$|(?=[\d*†‡§¶,])))+", names.strip()):
                    author_lines = []
                if author_lines:
                    ax0 = min(min(l["box"][0] for l in author_lines), min(b.x0 for b in orcid_boxes))
                    ay0 = min(min(l["box"][1] for l in author_lines), min(b.y0 for b in orcid_boxes))
                    ax1 = max(max(l["box"][2] for l in author_lines), max(b.x1 for b in orcid_boxes))
                    ay1 = max(max(l["box"][3] for l in author_lines), max(b.y1 for b in orcid_boxes))
                    author_sizes = [s["size"] for l in author_lines for s in l["spans"] if s["text"].strip()]
                    med_size = median(author_sizes) if author_sizes else 9.0
                    if med_size <= 13.0 and (ay1 - ay0) <= page.rect.height * 0.25:
                        rect = fitz.Rect(ax0 - 1.5, ay0 - 1.5, ax1 + 1.5, ay1 + 1.5) & page.rect
                        # 字框带上下留白，与邻行略有重叠属正常；在两行交界处分开。
                        for l in lines:
                            o = fitz.Rect(l["box"])
                            if l in author_lines or not l["text"].strip() or not rect.intersects(o):
                                continue
                            if o.y0 > ay1 - med_size * .3:
                                rect.y1 = min(rect.y1, (o.y0 + ay1) / 2)
                            elif o.y1 < ay0 + med_size * .3:
                                rect.y0 = max(rect.y0, (o.y1 + ay0) / 2)
                        if not any(
                            l not in author_lines and l["text"].strip()
                            and (rect & fitz.Rect(l["box"])).height > med_size * .15
                            and rect.intersects(fitz.Rect(l["box"]))
                            for l in lines
                        ):
                            for p in plans:  # 单位区从作者区下缘开始，免得清除时伤到作者行
                                if p["kind"] == "affiliations" and p["box"][1] < rect.y1 < p["box"][3]:
                                    p["box"][1] = rect.y1
                            plans.append(dict(
                                kind="authors",
                                box=[rect.x0, rect.y0, rect.x1, rect.y1],
                                lines=sorted(author_lines, key=lambda l: (l["box"][1], l["box"][0])),
                                restore_links=True,
                            ))
    copyright_lines = [l for l in lines if l["box"][1] > page.rect.height*.85 and "©" in l["text"]
                       and re.search(r"permission|copyright|reserved", l["text"], re.I)]
    for line in copyright_lines:
        following = [l for l in lines if 0 < l["box"][1]-line["box"][3] < 7 and "http" in l["text"]]
        if len(following) != 1:
            continue
        block = [line, following[0]]
        bottom = following[0]["box"][3]
        next_y = min((l["box"][1] for l in lines if l["box"][1] > bottom+1), default=bottom+10)
        plans.append(dict(kind="copyright", box=[left,line["box"][1]-1,right,min(next_y-2,bottom+10)], lines=block))
    return plans


def split_masthead_rows(page):
    """首页顶部被并成一段的独立内容拆开：并排的标签，以及居中的作者行与单位行。

    “Letter”和“Editors’ Suggestion”各有自己的底框，合译后只会挤进第一个框。
    """
    import copy
    from linguafloat.document_geometry import source_style, union
    from linguafloat.document_scientific import _single_parts, composition_chars
    changes, rebuilt = [], []
    height = page.cropbox.box.y2 if page.cropbox and page.cropbox.box else 0
    for paragraph in page.pdf_paragraph:
        box, size = paragraph.box, paragraph.pdf_style.font_size if paragraph.pdf_style else 0
        groups = []
        if page.page_number == 0 and box and size and not paragraph.vertical and box.y > height*.7 and box.y2-box.y < size*3.2:
            groups = _masthead_groups(_single_parts(paragraph), size)
        if len(groups) < 2:
            rebuilt.append(paragraph)
            continue
        for index, parts in enumerate(groups):
            chars = [c for p in parts for c in composition_chars(p)]
            clone = copy.copy(paragraph)
            clone.pdf_paragraph_composition = parts
            clone.pdf_style = source_style(parts, paragraph.pdf_style)
            clone.box = union([c.box for c in chars if (c.char_unicode or '').strip()])
            clone.unicode = ''.join(c.char_unicode or '' for c in chars).strip()
            # 各段按自己的字符取绘制顺序，否则后一个标签会先于自己的底框画出而被盖住。
            orders = [c.render_order for c in chars if c.render_order is not None]
            if orders:
                clone.render_order = min(orders)
            if clone.debug_id is not None:
                clone.debug_id = f'{clone.debug_id}-row{index+1}'
            rebuilt.append(clone)
        changes.append(dict(kind='masthead_rows', count=len(groups)))
    if changes:
        page.pdf_paragraph[:] = rebuilt
    return changes


def _masthead_groups(parts, size):
    from collections import Counter
    from linguafloat.document_scientific import composition_chars
    rows = []
    for part in parts:
        chars = [c for c in composition_chars(part) if (c.char_unicode or '').strip()]
        if any(not c.box or c.vertical or not c.pdf_style for c in chars) or part.pdf_formula and (
                part.pdf_formula.pdf_curve or part.pdf_formula.pdf_form):
            return []
        if not chars:
            if rows:
                rows[-1][-1].append((part, None))
            continue
        x, x2 = min(c.box.x for c in chars), max(c.box.x2 for c in chars)
        middle = sum(c.box.y+c.box.y2 for c in chars)/len(chars)/2
        last = next((v for _, v in reversed(rows[-1][-1]) if v), None) if rows else None
        value = (x, x2, middle, chars)
        if last is None or abs(middle-last[2]) > size*.6:
            rows.append([[(part, value)]])
        elif x-last[1] > size*4:
            rows[-1].append([(part, value)])
        else:
            rows[-1][-1].append((part, value))
    glyphs = lambda group: [c for _, v in group if v for c in v[3]]
    wordy = lambda group: sum(c.char_unicode.isalpha() for c in glyphs(group)) >= 4
    pieces = lambda groups: [[p for p, _ in g] for g in groups]
    if len(rows) == 1:
        return pieces(rows[0]) if len(rows[0]) > 1 and all(map(wordy, rows[0])) else []
    if len(rows) != 2 or any(len(r) != 1 or not wordy(r[0]) for r in rows):
        return []
    spans, fonts = [], []
    for (group,) in rows:
        values = [v for _, v in group if v]
        spans.append((min(v[0] for v in values), max(v[1] for v in values)))
        fonts.append(Counter(c.pdf_style.font_id for c in glyphs(group)).most_common(1)[0])
    (a, a2), (b, b2) = spans
    # 两行各自居中、宽窄不同，且整行换了字体，才是两项独立内容；普通段落的末行靠左。
    if (abs((a+a2)-(b+b2)) < size*1.2 and abs(a-b) > size*2 and fonts[0][0] != fonts[1][0]
            and all(count >= len(glyphs(r[0]))*.8 for (_, count), r in zip(fonts, rows))):
        return pieces([rows[0][0], rows[1][0]])
    return []


def paragraph_in_plan(paragraph, page_height, plans):
    import pymupdf as fitz
    box = paragraph.box
    if not box:
        return False
    rect = fitz.Rect(box.x, page_height-box.y2, box.x2, page_height-box.y)
    return any((rect & fitz.Rect(p["box"])).get_area() > rect.get_area()*.65 for p in plans)


def restore_affiliation_links(source, page, plan, places):
    """机构名换成译文后，原来指向机构的链接（ror.org 等）放到对应的译文行上。"""
    import pymupdf as fitz
    existing = [(link.get("uri"), fitz.Rect(link["from"])) for link in page.get_links()]
    for link in source.get_links():
        uri = link.get("uri") or ""
        if link.get("kind") != fitz.LINK_URI or not uri:
            continue
        area = fitz.Rect(link["from"])
        middle = (area.y0+area.y1)/2
        owner = next((i for i, line in enumerate(plan["lines"]) if line["box"][1] <= middle <= line["box"][3]
                      and line["box"][0]-2 <= area.x0 and area.x1 <= line["box"][2]+2), None)
        for item, box in places if owner is not None else ():
            target = fitz.Rect(box)
            if item == owner and not any(u == uri and r.intersects(target) for u, r in existing):
                page.insert_link({"kind": fitz.LINK_URI, "from": target, "uri": uri})
                existing.append((uri, target))


def centered_overlay(page, plan, texts, target, control, font_pair=("", "")):
    """Keep identifiers raised and choose two copyright lines before three."""
    import pymupdf as fitz
    from linguafloat.document_layout import font_scales
    box = fitz.Rect(plan["box"])
    size = median(s["size"] for l in plan["lines"] for s in l["spans"] if len(s["text"]) > 2)
    font = fitz.Font({"ja":"japan", "ko":"korea"}.get(target,"china-s"))
    resolver = None
    if font_pair[0]:
        from linguafloat.document_fonts import FitzFontResolver
        resolver = FitzFontResolver(*font_pair)
    def width(text, fontsize):
        return (sum(face.text_length(run, fontsize=fontsize) for run, face in resolver.runs(text))
                if resolver else font.text_length(text, fontsize=fontsize))
    def draw(p, origin, text, fontsize):
        if resolver:
            resolver.draw_line(p, origin, text, fontsize=fontsize)
        else:
            p.insert_text(origin, text, fontname="LFMeta", fontsize=fontsize)
    if any(not font.has_glyph(ord(c)) for _, text in texts for c in text if not c.isspace()):
        return None
    for scale in font_scales(size):
        fs = size*scale
        for spacing in (1.3,1.2):
            control.checkpoint()
            rows, owners = [], []
            for item, (label, text) in enumerate(texts):
                text = re.sub(r"\s+", " ", text).strip()
                # Wrap at whitespace or between CJK glyphs, never inside a URL.
                tokens = re.findall(r"https?://\S+|[\u3400-\u9fff]|[^\s\u3400-\u9fff]+\s*", text)
                row = ""
                first = True
                for token in tokens:
                    prefix = width(label,fs*.75)+2 if first and label else 0
                    if row and width(row+token,fs)+prefix > box.width:
                        rows.append((label if first else "",row.strip()))
                        owners.append(item)
                        first,row = False,""
                    row += token
                if row:
                    rows.append((label if first else "",row.strip()))
                    owners.append(item)
            if plan["kind"] == "copyright" and len(rows) > 3:
                continue
            if any(width(t,fs)+width(n,fs*.75)+2 > box.width for n,t in rows):
                continue
            height = fs + max(0,len(rows)-1)*fs*spacing
            if height > box.height:
                continue
            with fitz.open() as overlay:
                p = overlay.new_page(width=page.rect.width,height=page.rect.height)
                if not resolver:
                    p.insert_font(fontname="LFMeta",fontbuffer=font.buffer)
                y, places = box.y0+fs, []
                for (label,text), item in zip(rows, owners):
                    label_width = width(label,fs*.75)+2 if label else 0
                    line_width = width(text,fs)+label_width
                    x = (box.x0+box.x1-line_width)/2
                    if label:
                        draw(p,(x,y-fs*.32),label,fs*.75)
                    draw(p,(x+label_width,y),text,fs)
                    places.append((item, [x+label_width, y-fs*.9, x+line_width, y+fs*.2]))
                    y += fs*spacing
                overlay.subset_fonts()
                return overlay.tobytes(), dict(size=fs,rows=len(rows), places=places, font_policy=resolver.report() if resolver else {})
    return None


def repair_frontmatter(source, page, translator):
    # 用完还原位置，否则后面的校对请求会被误记成“作者单位”。
    previous = getattr(translator, 'location', None)
    try:
        return _repair_frontmatter(source, page, translator)
    finally:
        if previous is not None:
            translator.location = previous


def _repair_frontmatter(source, page, translator):
    import pymupdf as fitz
    from linguafloat.document_core import DocumentError
    records = []
    for plan in plan_frontmatter(source):
        boundary = translator.job.reference_boundary if translator.job.skip_references else {}
        if boundary:
            from linguafloat.document_references import reference_boxes, reference_page_only
            if reference_page_only(boundary, source.number):
                continue
            if any(fitz.Rect(plan["box"]).intersects(fitz.Rect(box))
                   for box in reference_boxes(boundary, source.number)):
                continue
        translator.control.checkpoint()
        rect = fitz.Rect(plan["box"])
        kind = plan["kind"]
        def prepare():
            texts = []
            for line in plan["lines"]:
                text = line["text"]
                label = ""
                if kind == "affiliations":
                    match = re.match(r"^(\d+)\s*(.*)",text)
                    label,text = match.groups()
                if "http" in text:
                    # Keep the complete legal link in its own row.
                    reference=re.fullmatch(r"See (https?://\S+) for more information\.",text.strip())
                    value = "更多信息："+reference[1] if reference and translator.job.target=="zh-Hans" else text
                else:
                    translator.location = f"PDF 第 {source.number+1} 页 · {kind} {label}"
                    value = translator.translate_fragment(text, "Academic front matter. Preserve institution names, addresses, postal codes and copyright identifiers.",part=kind)
                texts.append((label,value))
            fitted = centered_overlay(page,plan,texts,translator.job.target,translator.control,
                                      (getattr(translator.job,"chinese_font",""), getattr(translator.job,"latin_font","")))
            if not fitted:
                raise DocumentError(f"[论文信息排版失败] 第 {source.number+1} 页 {kind}：无法在原页安全区域内完整排入。译文缓存已保留。")
            return fitted
        issue = {}
        try:
            fitted = None if kind == "authors" else prepare()
        except Exception as error:
            from linguafloat.document_failures import diagnostic
            issue = diagnostic(error, "论文信息翻译/排版")
            fitted = None
        # This band is source-verified metadata, with neighboring body/footer excluded.
        page.add_redact_annot(rect,fill=False,cross_out=False)
        page.apply_redactions(images=0,graphics=0,text=0)
        if fitted is None:
            from linguafloat.document_clip import show_source_region
            if plan.get("restore_links"):
                page.draw_rect(rect, color=None, fill=(1, 1, 1), overlay=True)
            show_source_region(page,rect,source.parent,source.number)
            if plan.get("restore_links"):
                existing = list(page.get_links())
                for link in source.get_links():
                    uri = link.get("uri", "")
                    if link.get("kind") != fitz.LINK_URI or not uri:
                        continue
                    lbox = fitz.Rect(link["from"]) & source.rect
                    if lbox.is_empty or not (rect + (-2, -2, 2, 2)).contains(lbox):
                        continue
                    if any(e.get("uri") == uri and fitz.Rect(e["from"]).intersects(lbox) for e in existing):
                        continue
                    rec = {"kind": fitz.LINK_URI, "from": lbox, "uri": uri}
                    page.insert_link(rec)
                    existing.append(rec)
        else:
            with fitz.open(stream=fitted[0],filetype="pdf") as overlay:
                page.show_pdf_page(page.rect,overlay,0)
            places = fitted[1].pop("places", [])
            if kind == "affiliations":
                restore_affiliation_links(source, page, plan, places)
            if kind == "copyright":
                for line in plan["lines"]:
                    for url in re.findall(r"https?://[^\s]+",line["text"]):
                        page.insert_link({"kind":fitz.LINK_URI,"from":rect,"uri":url})
        records.append(dict(page=source.number+1,kind=kind,box=list(rect),
            **(dict(issue, status="untranslated", coordinates="top-left") if issue else (fitted[1] if fitted else {}))))
    return records
