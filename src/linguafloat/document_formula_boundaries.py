"""Scope BabelDOC's formula merge to uninterrupted runs in source order."""
from contextlib import contextmanager
from copy import copy


def unfold_inline_wrap(unit, paragraph, size):
    """Rejoin a short inline equation wrapped across the source column margin."""
    from babeldoc.format.pdf.document_il import Box
    from linguafloat.document_geometry import union
    f=unit.formular; frame=paragraph.box
    if (not f or not f.box or not frame or not size or paragraph.vertical
            or paragraph.layout_label not in {'plain text', 'table_caption', 'figure_caption'}
            or f.pdf_form or f.box.x2-f.box.x < (frame.x2-frame.x)*.85):
        return unit
    chars=f.pdf_character
    if len(chars)<4 or any(c.vertical or not c.box or not c.visual_bbox or not c.visual_bbox.box for c in chars):
        return unit
    transitions=[i for i in range(1,len(chars)) if chars[i-1].box.x-chars[i].box.x > (frame.x2-frame.x)*.55]
    if len(transitions)!=1: return unit
    i=transitions[0]; left,right=chars[:i],chars[i:]
    if not left or not right or len({c.xobj_id for c in chars if (c.char_unicode or '').strip()})!=1: return unit
    a=union([c.box for c in left]); b=union([c.box for c in right]); width=frame.x2-frame.x
    if (abs(frame.x2-a.x2)>size*1.5 or abs(frame.x-b.x)>size*1.5 or
            a.x-b.x2 < size or a.x2-a.x+b.x2-b.x+size>width or
            max(a.y2-a.y,b.y2-b.y)>size*1.9): return unit
    # Each line needs a shared body-size baseline; a stacked fraction, matrix,
    # or a script on another baseline isn't a source-line continuation.
    def baseline(cs,least=2):
        data=[c.box.y for c in cs if (c.char_unicode or '').strip() and c.pdf_style and c.pdf_style.font_size
              and .9*size<=c.pdf_style.font_size<=1.1*size]
        if len(data)>=least and max(data)-min(data)<size*.28: return sorted(data)[len(data)//2]
    upper,lower=baseline(left),baseline(right)
    # “σ | = 167”“Q_ave | = 1.38”：一侧只有一个正文大小的字符时，另一侧基线可靠就以它为准。
    if upper is None and lower is not None: upper=baseline(left,1)
    elif lower is None and upper is not None: lower=baseline(right,1)
    if upper is not None and lower is None:
        # 下半行只有一个小号分数时，用上半行同样结构的分数推算行差。
        def levels(cs):
            small=[c.box.y for c in cs if (c.char_unicode or '').strip()]
            return max(small),min(small),len(small)
        scripts=[c for c in left if (c.char_unicode or '').strip() and c.pdf_style and (c.pdf_style.font_size or size)<.9*size]
        above=[c for c in scripts if c.box.y>upper+size*.2]; below=[c for c in scripts if c.box.y<upper-size*.2]
        top,bottom,count=levels(right) if any((c.char_unicode or '').strip() for c in right) else (0,0,0)
        if above and below and count>=2:
            high,low=max(c.box.y for c in above),min(c.box.y for c in below)
            if abs((high-low)-(top-bottom))<size*.05: lower=upper-(high-top)
    if upper is None or lower is None or not size*.85<upper-lower<size*1.85: return unit
    # 分数线跟着自己那半行走；不是短横线、归属不清或已移动过的一律不动。
    moved_rules=[]
    for curve in f.pdf_curve:
        c=getattr(curve,'box',None)
        if not c or c.y2-c.y>size*.1 or c.x2-c.x>size*3 or curve.relocation_transform:return unit
        def on(area):return area.x-size*.3<=c.x and c.x2<=area.x2+size*.3 and area.y-size*.3<=c.y<=area.y2+size*.3
        if on(a)==on(b):return unit
        moved_rules.append(on(b))
    dx=a.x2+size*.16-b.x; dy=upper-lower
    def shifted(box): return Box(box.x+dx,box.y+dy,box.x2+dx,box.y2+dy)
    new_chars=list(left)
    for c in right:
        clone=copy(c); clone.box=shifted(c.box); clone.visual_bbox=copy(c.visual_bbox); clone.visual_bbox.box=shifted(c.visual_bbox.box); new_chars.append(clone)
    curves=[]
    for curve,move in zip(f.pdf_curve,moved_rules):
        if move:
            curve=copy(curve);curve.box=shifted(curve.box);curve.relocation_transform=[1.0,0.0,0.0,1.0,dx,dy]
        curves.append(curve)
    new=copy(f);new.pdf_character=new_chars;new.pdf_curve=curves;new.box=union([v for c in new_chars for v in (c.box,c.visual_bbox.box)])
    new.y_offset=new.box.y-upper; new.x_offset=0; new.x_advance=0; new.is_corner_mark=False
    clone=copy(unit); clone.formular=new;clone.box_cache=clone.height_cache=clone.width_cache=None
    return clone


def _barrier(parts, pos):
    part = parts[pos]
    if part.pdf_formula is not None:
        return False
    line = part.pdf_line
    # Only known whitespace is transparent. Unknown content keeps its position.
    if not (line and line.pdf_character and all(
            (c.char_unicode or '').isspace() for c in line.pdf_character)):
        return True
    if not (0 < pos < len(parts)-1):
        return True
    left, right = parts[pos-1].pdf_formula, parts[pos+1].pdf_formula
    if not left or not right or left.line_id != right.line_id or not left.box or not right.box:
        return True
    a, b = left.box, right.box
    height = max(a.y2-a.y, b.y2-b.y)
    return min(a.y2,b.y2) < max(a.y,b.y) or max(a.x-b.x2,b.x-a.x2) > height


def release_leading_commas(engine, page):
    """公式开头的逗号先拆成正文。

    BabelDOC 按逗号拆公式时会丢掉前面没有内容的逗号，“ψ₁, ψ₂”就成了“ψ₁ ψ₂”。
    """
    from babeldoc.format.pdf.document_il import PdfFormula, PdfLine, PdfParagraphComposition
    for paragraph in page.pdf_paragraph or ():
        result, changed = [], False
        for part in paragraph.pdf_paragraph_composition or ():
            formula = part.pdf_formula
            chars = formula.pdf_character if formula else []
            if (len(chars) < 2 or chars[0].char_unicode != ',' or chars[1].char_unicode == ','
                    or formula.pdf_curve or formula.pdf_form or not engine.should_split_formula(formula)):
                result.append(part)
                continue
            line = PdfLine(pdf_character=chars[:1])
            engine.update_line_data(line)
            rest = PdfFormula(pdf_character=chars[1:], line_id=formula.line_id)
            engine.update_formula_data(rest)
            result += [PdfParagraphComposition(pdf_line=line), PdfParagraphComposition(pdf_formula=rest)]
            changed = True
        if changed:
            paragraph.pdf_paragraph_composition = result


@contextmanager
def formula_boundaries():
    from babeldoc.format.pdf.document_il.midend.styles_and_formulas import StylesAndFormulas

    original = StylesAndFormulas.merge_overlapping_formulas
    split_commas = StylesAndFormulas.process_comma_formulas

    def commas(engine, page):
        release_leading_commas(engine, page)
        split_commas(engine, page)

    def scoped(engine, page):
        paragraphs = []
        spans = []
        for paragraph in page.pdf_paragraph:
            parts = paragraph.pdf_paragraph_composition
            if sum(p.pdf_formula is not None for p in parts) < 2:
                continue
            groups, start = [], 0
            for pos, part in enumerate(parts):
                if _barrier(parts, pos):
                    groups.extend((parts[start:pos], [part]))
                    start = pos + 1
            groups.append(parts[start:])
            for index, group in enumerate(groups):
                if sum(p.pdf_formula is not None for p in group) >= 2:
                    fragment = copy(paragraph)
                    fragment.pdf_paragraph_composition = group
                    spans.append(fragment)
                    groups[index] = fragment
            paragraphs.append((paragraph, groups))
        subset = copy(page)
        subset.pdf_paragraph = spans
        original(engine, subset)
        for paragraph, groups in paragraphs:
            paragraph.pdf_paragraph_composition = [p for group in groups for p in
                (group if isinstance(group, list) else group.pdf_paragraph_composition)]

    StylesAndFormulas.merge_overlapping_formulas = scoped
    StylesAndFormulas.process_comma_formulas = commas
    try:
        yield
    finally:
        StylesAndFormulas.merge_overlapping_formulas = original
        StylesAndFormulas.process_comma_formulas = split_commas
