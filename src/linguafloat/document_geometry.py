"""Source-grounded grouping and geometry repairs for preserved-layout PDFs."""
from __future__ import annotations

import copy
import re
import unicodedata
from collections import Counter


def box_of(item):
    visual = getattr(item, "visual_bbox", None)
    return visual.box if visual and visual.box else getattr(item, "box", None)


def union(boxes):
    from babeldoc.format.pdf.document_il import Box
    boxes = [b for b in boxes if b is not None]
    return Box(min(b.x for b in boxes), min(b.y for b in boxes),
               max(b.x2 for b in boxes), max(b.y2 for b in boxes)) if boxes else None


def owns(box, char):
    b = box_of(char)
    return b and box.x - .3 <= (b.x+b.x2)/2 <= box.x2 + .3 and box.y - .3 <= (b.y+b.y2)/2 <= box.y2 + .3


def source_style(parts, fallback):
    from linguafloat.document_scientific import composition_chars
    styles = [c.pdf_style for p in parts if not p.pdf_formula for c in composition_chars(p)
              if c.pdf_style and c.pdf_style.font_size and (c.char_unicode or '').strip()]
    if not styles:
        return copy.copy(fallback)
    counts = Counter((s.font_id, s.font_size) for s in styles)
    key = counts.most_common(1)[0][0]
    return copy.copy(next(s for s in styles if (s.font_id, s.font_size) == key))


def attach_detached_citations(page):
    """Rejoin a raised numeric native fragment to its unique preceding glyph.

    Only source coordinates decide ownership. No translated word matching or
    guessed citation placement is used. Subscripts, equal-size data and
    ambiguous owners remain untouched.
    """
    from babeldoc.format.pdf.document_il import PdfFormula, PdfParagraphComposition as Part
    from linguafloat.document_scientific import composition_chars
    changes = []
    for orphan in list(page.pdf_paragraph):
        if not re.fullmatch(r'\d{1,3}(?:\s*[,–−-]\s*\d{1,3})*', (orphan.unicode or '').strip()):
            continue
        scripts = [c for part in orphan.pdf_paragraph_composition for c in composition_chars(part)]
        if not scripts or any(not c.box or not c.pdf_style for c in scripts):
            continue
        if any(p.pdf_formula and (p.pdf_formula.pdf_curve or p.pdf_formula.pdf_form)
               for p in orphan.pdf_paragraph_composition):
            continue
        sb = union([c.box for c in scripts])
        script_size = max(c.pdf_style.font_size or 0 for c in scripts)
        matches = []
        for owner in page.pdf_paragraph:
            if owner is orphan or sum(c.isalpha() for c in owner.unicode or '') < 6:
                continue
            candidates = []
            for index, part in enumerate(owner.pdf_paragraph_composition):
                if part.pdf_formula:
                    continue
                for offset, c in enumerate(composition_chars(part)):
                    if not c.box or not c.pdf_style or not (c.char_unicode or '').strip():
                        continue
                    size = c.pdf_style.font_size or 0
                    gap, lift = sb.x-c.box.x2, sb.y-c.box.y
                    if (size and script_size < size*.85 and -.1 <= gap <= max(1.5,size*.3)
                            and size*.15 <= lift <= size*.85
                            and all(s.xobj_id == c.xobj_id for s in scripts)):
                        candidates.append((gap,index,offset,c))
            if candidates:
                matches.append((owner,min(candidates,key=lambda x:abs(x[0]))))
        if len(matches) != 1:
            continue
        owner,(_,index,offset,base) = matches[0]
        part=owner.pdf_paragraph_composition[index]
        chars=composition_chars(part)
        replacement=[]
        for subset in (chars[:offset+1],scripts,chars[offset+1:]):
            if not subset:
                continue
            if subset is scripts:
                replacement.append(Part(pdf_formula=PdfFormula(box=sb,pdf_character=scripts,
                    x_offset=0,y_offset=sb.y-base.box.y,x_advance=0,is_corner_mark=True)))
            elif part.pdf_character:
                replacement.extend(Part(pdf_character=c) for c in subset)
            else:
                kind='pdf_line' if part.pdf_line else 'pdf_same_style_characters'
                container=copy.copy(getattr(part,kind));container.pdf_character=list(subset)
                container.box=union([c.box for c in subset])
                replacement.append(Part(**{kind:container}))
        owner.pdf_paragraph_composition[index:index+1]=replacement
        from babeldoc.format.pdf.document_il.utils.layout_helper import get_char_unicode_string
        owner.unicode=get_char_unicode_string([c for p in owner.pdf_paragraph_composition for c in composition_chars(p)])
        page.pdf_paragraph.remove(orphan)
        changes.append(dict(kind='detached_citation',text=orphan.unicode,owner=owner.debug_id))
    return changes


def split_source_columns(page, source_lines):
    """Split a merged source paragraph only when native lines prove a gutter.

    This runs before translation, preserving the glyph objects and their IDs.
    Full-width lines and formulas crossing the proposed gutter veto the split.
    """
    from babeldoc.format.pdf.document_il import Box, PdfParagraphComposition
    from linguafloat.document_scientific import composition_chars
    changes = []
    rebuilt = []
    for paragraph in page.pdf_paragraph:
        b = paragraph.box
        if not b or b.x2-b.x < 200 or b.y2-b.y < 18:
            rebuilt.append(paragraph)
            continue
        middle = (b.x+b.x2)/2
        lines = [r for r in source_lines if r[0] >= b.x-3 and r[2] <= b.x2+3
                 and b.y-3 <= (r[1]+r[3])/2 <= b.y2+3 and r[2]-r[0] > (b.x2-b.x)*.18]
        left = [r for r in lines if r[2] < middle]
        right = [r for r in lines if r[0] > middle]
        if len(left) < 3 or len(right) < 3 or len(left)+len(right) != len(lines):
            rebuilt.append(paragraph)
            continue
        low, high = max(r[2] for r in left), min(r[0] for r in right)
        overlap = min(max(r[3] for r in left), max(r[3] for r in right))-max(min(r[1] for r in left), min(r[1] for r in right))
        if high-low < 5 or overlap < 18:
            rebuilt.append(paragraph)
            continue
        gutter = (low+high)/2
        groups = [[], []]
        safe = True
        for part in paragraph.pdf_paragraph_composition:
            chars = composition_chars(part)
            if not chars or any(not c.box for c in chars):
                safe = False
                break
            sides = [int((c.box.x+c.box.x2)/2 > gutter) for c in chars]
            formula_box = union([part.pdf_formula.box, *(box_of(c) for c in chars)]) if part.pdf_formula else None
            # Formula boxes can include trailing advances through the gutter.
            # Keep the expression atomic, but veto only if its glyphs span both
            # sides or its box reaches the opposite column's native text.
            if part.pdf_formula and (len(set(sides)) != 1 or
                                     (sides[0] == 0 and formula_box.x2 > high + .5) or
                                     (sides[0] == 1 and formula_box.x < low - .5)):
                safe = False
                break
            if len(set(sides)) == 1:
                groups[sides[0]].append(part)
            else:
                # A detected line can itself contain both columns. Split its
                # glyph list without recreating fonts, symbols or coordinates.
                for side in (0, 1):
                    subset = [c for c, s in zip(chars, sides) if s == side]
                    name = "pdf_line" if part.pdf_line else "pdf_same_style_characters"
                    container = copy.copy(getattr(part, name))
                    if container is None:
                        safe = False
                        break
                    container.pdf_character = subset
                    container.box = union([c.box for c in subset])
                    groups[side].append(PdfParagraphComposition(**{name: container}))
        if not safe or not all(groups):
            rebuilt.append(paragraph)
            continue
        for side, parts in enumerate(groups):
            clone = copy.copy(paragraph)
            clone.pdf_paragraph_composition = parts
            clone.pdf_style = source_style(parts, paragraph.pdf_style)
            column_lines = left if side == 0 else right
            clone.box = Box(min(r[0] for r in column_lines), b.y,
                            max(r[2] for r in column_lines), b.y2)
            # The engine's glyph bounds include formula advances outside the
            # visible source line. They must not widen the translation frame
            # back across the verified native gutter.
            clone.unicode = " ".join("".join(c.char_unicode or "" for c in composition_chars(p)) for p in parts)
            if clone.debug_id is not None:
                clone.debug_id = f"{clone.debug_id}-col{side+1}"
            rebuilt.append(clone)
        changes.append(dict(page=page.page_number+1, kind="source_columns", gutter=[low, high],
                            source_box=[b.x,b.y,b.x2,b.y2]))
    page.pdf_paragraph[:] = rebuilt
    return changes


def protected_pdf_box(area, height):
    if 'pdf_box' in area:
        return tuple(area['pdf_box'])
    x0,y0,x1,y1=area['box']
    return (x0,height-y1,x1,height-y0)


def _is_caption_or_footnote_bleed(text):
    """True only for empty whitespace or clear table caption/footnote prose, not sparse table rows."""
    if not text:
        return True
    if re.match(r'^(?:table|tab\.|note|the\s+table|表|注)\b', text, re.I):
        return True
    # Require prose sentence structure (lowercase words + common prose connectors/verbs), not tabular numbers/symbols.
    words = re.findall(r'[A-Za-z]+', text)
    if len(words) >= 6 and re.search(r'\b(?:the|is|are|was|were|by|from|and|for|with|that|this|shows?|lists?|indicates?|verified|measured)\b', text, re.I):
        return True
    return False


def _trim_ruled_table_bleed(page, rect):
    """Trim bounded DocLayout table box bleed past outer horizontal rules when it clips captions/footnotes."""
    import pymupdf as f
    if page.rotation or rect.height < 24 or rect.width < 40:
        return rect
    wide_rules = []
    min_rule_w = min(rect.width * 0.65, page.rect.width * 0.4)
    for dr in page.get_drawings():
        r = dr["rect"]
        if r.height > 2.5 or r.width < min_rule_w:
            continue
        x_ov = min(r.x1, rect.x1) - max(r.x0, rect.x0)
        if x_ov < rect.width * 0.5:
            continue
        if rect.y0 - 2.0 <= r.y0 <= rect.y1 + 2.0:
            wide_rules.append(r)
    if len(wide_rules) < 2:
        return rect
    top_y = min(r.y0 for r in wide_rules)
    bot_y = max(r.y1 for r in wide_rules)
    # Only treat top_y..bot_y as outer table rules if they span the bulk of the table box,
    # never for open-bottom or header-only ruled tables.
    if bot_y - top_y < max(20.0, rect.height * 0.65):
        return rect
    trimmed = f.Rect(rect)
    max_bleed = 28.0
    # Trim bounded top bleed into caption above topmost horizontal table rule.
    if 2.0 < (top_y - trimmed.y0) <= max_bleed:
        band = f.Rect(trimmed.x0 - 2, max(0.0, trimmed.y0 - 2.0), trimmed.x1 + 2, top_y - 0.5) & page.rect
        band_text = " ".join(page.get_textbox(band).split())
        if _is_caption_or_footnote_bleed(band_text):
            trimmed.y0 = top_y - 1.5
    # Trim bounded bottom bleed into caption/footnote below bottommost horizontal table rule.
    if 2.0 < (trimmed.y1 - bot_y) <= max_bleed:
        # Read native lines overlapping the bleed strip [bot_y + 0.5, trimmed.y1 + 2.0] without peeking far below.
        band = f.Rect(trimmed.x0 - 2, bot_y + 0.5, trimmed.x1 + 2, trimmed.y1 + 2.0) & page.rect
        band_text = " ".join(page.get_textbox(band).split())
        if not band_text:
            # A bleed edge may graze the top 1-2pt of a footnote line immediately below bot_y.
            peek = f.Rect(trimmed.x0 - 2, bot_y + 0.5, trimmed.x1 + 2, trimmed.y1 + 6.0) & page.rect
            peek_text = " ".join(page.get_textbox(peek).split())
            if _is_caption_or_footnote_bleed(peek_text):
                trimmed.y1 = bot_y + 1.5
        elif _is_caption_or_footnote_bleed(band_text):
            trimmed.y1 = bot_y + 1.5
    return trimmed if trimmed.y1 > trimmed.y0 + 10.0 else rect


def source_graphic_area(page, area):
    """Map displayed detector coordinates back to the native PDF before applying IL masks."""
    import pymupdf as f
    rect = f.Rect(area['box'])
    if area.get('kind') == 'table':
        rect = _trim_ruled_table_bleed(page, rect)
    matrix = page.transformation_matrix * page.rotation_matrix
    return dict(area, box=list(rect), pdf_box=list(rect * ~matrix))


def exclude_graphic_glyphs(page, areas):
    """Remove protected source glyphs before requests, not whole mixed blocks.

    Caption/body portions of a detector-merged paragraph remain independently
    translatable. Formula compositions stay atomic. Restoration uses the same
    figure rectangles, so excluded content is recovered from the original PDF.
    """
    if not areas:
        return
    from babeldoc.format.pdf.document_il import Box, PdfParagraphComposition
    from linguafloat.document_scientific import composition_chars
    height = page.cropbox.box.y2-page.cropbox.box.y
    boxes = [Box(*protected_pdf_box(r,height)) for r in areas]
    rebuilt = []
    for paragraph in page.pdf_paragraph:
        pieces, touched = [], False
        for part in paragraph.pdf_paragraph_composition:
            chars = composition_chars(part)
            selected = [c for c in chars if not any(owns(b, c) for b in boxes)]
            if len(selected) == len(chars):
                pieces.append(part)
                continue
            touched = True
            if not selected:
                continue
            if part.pdf_formula:
                # A boundary-cut expression is not safe to send as a fragment.
                # Keep it together outside the protected area; original figure
                # restoration still takes precedence over its interior pixels.
                pieces.append(part)
                continue
            name = "pdf_line" if part.pdf_line else "pdf_same_style_characters"
            container = copy.copy(getattr(part, name))
            if container is not None:
                container.pdf_character = selected
                container.box = union([c.box for c in selected])
                pieces.append(PdfParagraphComposition(**{name: container}))
        if not touched:
            rebuilt.append(paragraph)
        elif pieces:
            paragraph.pdf_paragraph_composition = pieces
            paragraph.pdf_style = source_style(pieces, paragraph.pdf_style)
            glyphs = [c for p in pieces for c in composition_chars(p)]
            paragraph.box = union([c.box for c in glyphs])
            paragraph.unicode = " ".join("".join(c.char_unicode or "" for c in composition_chars(p)) for p in pieces)
            rebuilt.append(paragraph)
    page.pdf_paragraph[:] = rebuilt


def _within_caption(box, frame):
    return (frame.x - 1.5 <= box.x <= box.x2 <= frame.x2 + 1.5
            and frame.y - 2 <= box.y <= box.y2 <= frame.y2 + 2)


def stale_split_caption(page, regions):
    """Reject only a cached layout with the known overlapping fragment shape."""
    for kind, frame, _ in regions:
        if kind != 'caption':
            continue
        members = [p for p in page.pdf_paragraph if p.box and _within_caption(p.box, frame)]
        for carrier in members:
            size = getattr(carrier.pdf_style, 'font_size', 0) or 0
            if (not size or carrier.layout_label not in {'figure_caption', 'table_caption'}
                    or carrier.box.y2 - carrier.box.y < size * 1.7
                    or not re.match(r'^\s*(?:图|表|Fig(?:ure)?\.?|Table)\s*\d', carrier.unicode or '', re.I)):
                continue
            if any(p.layout_label == 'fallback_line' and p.xobj_id == carrier.xobj_id
                   and abs(p.box.x - carrier.box.x) <= size * .5
                   and carrier.box.y - 1.5 <= p.box.y < p.box.y2 <= carrier.box.y2 - size * .65
                   and p.box.x2 < carrier.box.x2 - size and (p.unicode or '').strip() for p in members):
                return True
    return False


def split_caption_groups(page, words, regions=()):
    """Locate caption rows with a source word crossing a detector boundary."""
    labels = {'figure_caption', 'table_caption'}
    marker = re.compile(r"^(?:Fig(?:ure)?\.?|Table|\u56fe|\u8868)\s*\d+", re.I)
    captions, fallback = {}, []
    for p in page.pdf_paragraph:
        if not p.box or not p.pdf_style or not p.pdf_style.font_size:
            continue
        if p.layout_label in labels:
            key = (p.layout_label, p.layout_id if p.layout_id is not None else id(p), p.xobj_id)
            captions.setdefault(key, []).append(p)
        elif p.layout_label == 'fallback_line':
            fallback.append(p)

    def boundary(left, right):
        a, b = left.box, right.box
        size = left.pdf_style.font_size
        if (abs((a.y+a.y2-b.y-b.y2)/2) > size*.28 or
                not -.35 <= b.x-a.x2 <= size*.8):
            return False
        return any(re.fullmatch(r'[A-Za-z][A-Za-z0-9-]+', word) and
                   w[0]+.4 < min(a.x2,b.x) <= max(a.x2,b.x) < w[2]-.4 and
                   w[1] <= (b.y+b.y2)/2 <= w[3] for word,w in words)

    groups = []
    for anchors in captions.values():
        first = min(anchors, key=lambda p:(-p.box.y2,p.box.x))
        size, linked, prefixes = first.pdf_style.font_size, [], []
        for p in fallback:
            if p.xobj_id != first.xobj_id or abs(p.pdf_style.font_size-size) > .35:
                continue
            is_prefix = (abs((p.box.y+p.box.y2-first.box.y-first.box.y2)/2) <= size*.28
                         and -.35 <= first.box.x-p.box.x2 <= size*.8
                         and marker.match(p.unicode or ''))
            if is_prefix:
                prefixes.append(p)
            if any(boundary(p,a) or boundary(a,p) for a in anchors):
                linked.append(p)
        if linked and len(prefixes) <= 1 and (prefixes or marker.match(first.unicode or '')):
            group = [*anchors, *linked, *(p for p in prefixes if p not in linked)]
            # One detector region can cover adjacent, separately numbered captions.
            if sum(bool(marker.match((p.unicode or '').lstrip())) for p in group) != 1:
                continue
            left = min(p.box.x for p in group)
            frames = [frame for kind, frame, _ in regions if kind == 'caption'
                      and all(_within_caption(p.box, frame) for p in group)]

            def backed(run):
                box = run.box
                row = sorted((w[0],word) for word,w in words if box.x-.5 <= (w[0]+w[2])/2 <= box.x2+.5
                             and abs(w[1]+w[3]-box.y-box.y2) <= size*.8)
                return ''.join(word for _,word in row) == ''.join((run.unicode or '').split())

            if len(frames) == 1:
                frame = frames[0]
                for p in fallback:
                    b = p.box
                    if (p in group or p.xobj_id != first.xobj_id or abs(p.pdf_style.font_size-size) > .35
                            or not (p.unicode or '').strip() or marker.match(p.unicode.lstrip())
                            or not _within_caption(b, frame) or abs(b.x - left) > size*.5
                            or b.y2 > first.box.y2 - size*.65 or not backed(p)):
                        continue
                    if any(abs(a.box.y+a.box.y2-b.y-b.y2) <= size*.56 and
                           -.35 <= a.box.x-b.x2 <= size*.8 for a in anchors):
                        group.append(p)
            for p in fallback:
                if (p in group or p.xobj_id != first.xobj_id or abs(p.pdf_style.font_size-size) > .35
                        or (p.unicode or '').strip().lower() not in {'or','and'}):
                    continue
                b = p.box
                if not any(abs(a.box.y+a.box.y2-b.y-b.y2) <= size*.56 and
                           -.35 <= b.x-a.box.x2 <= size*.8 for a in group):
                    continue
                if not backed(p):
                    continue
                wraps = [r for r in fallback if r not in group and r.xobj_id==p.xobj_id
                         and abs(r.pdf_style.font_size-size)<=.35 and abs(r.box.x-left)<=size*.5
                         and size*.65 < b.y-r.box.y < size*2 and backed(r)]
                if len(wraps)==1:
                    group.extend((p,wraps[0]))
            groups.append((first, group))
    owners = Counter(id(p) for _, group in groups for p in group)
    return [(first, group) for first, group in groups if all(owners[id(p)] == 1 for p in group)]


def repair_split_captions(page, words, regions=()):
    from babeldoc.format.pdf.document_il.utils.layout_helper import get_char_unicode_string
    from linguafloat.document_scientific import composition_chars

    changes = []
    for carrier, group in split_caption_groups(page, words, regions):
        if any(part.pdf_same_style_unicode_characters
               for p in group for part in p.pdf_paragraph_composition):
            continue  # Translated fragments cannot be recombined losslessly.
        size = carrier.pdf_style.font_size
        rows = []
        for p in sorted(group, key=lambda p:(-(p.box.y+p.box.y2)/2,p.box.x)):
            y = (p.box.y+p.box.y2)/2
            if not rows or abs(rows[-1][0]-y) > size*.28:
                rows.append((y, []))
            rows[-1][1].append(p)
        ordered = [p for _, row in rows for p in sorted(row,key=lambda p:p.box.x)]
        parts = [part for p in ordered for part in p.pdf_paragraph_composition]
        chars = [c for part in parts for c in composition_chars(part)]
        if not chars or len(chars) != len({id(c) for c in chars}):
            continue
        text = ' '.join(get_char_unicode_string(
            [c for p in sorted(row,key=lambda p:p.box.x) for part in p.pdf_paragraph_composition
             for c in composition_chars(part)]).strip() for _,row in rows)
        carrier.box = union([p.box for p in group])
        carrier.pdf_paragraph_composition = parts
        carrier.unicode = text
        joined = {id(p) for p in group}
        at = min(i for i,p in enumerate(page.pdf_paragraph) if id(p) in joined)
        page.pdf_paragraph[:] = [p for p in page.pdf_paragraph if id(p) not in joined]
        page.pdf_paragraph.insert(at, carrier)
        changes.append(dict(kind='joined_split_caption', count=len(group)))
    return changes


def join_split_single_line_titles(page, source_lines=()):
    """Rejoin horizontally fragmented title paragraphs that belong to one native source line.

    DocLayout occasionally splits a single-line section heading (e.g.
    '4. Direct detection of the spin Hall induced spin accumulation') into 2–3
    adjacent 'title' boxes on the exact same baseline, causing ugly horizontal
    gaps after translation. Only merges title boxes contained within one verified
    single source line with small horizontal inter-box gaps (never across column gutters).
    """
    if not source_lines:
        return []
    changes = []
    consumed = set()
    for lx0, ly0, lx1, ly1 in source_lines:
        line_h = ly1 - ly0
        if line_h <= 0 or (lx1 - lx0) < 20:
            continue
        candidates = []
        for p in page.pdf_paragraph:
            if id(p) in consumed or p.layout_label != "title" or not p.box or not p.pdf_style:
                continue
            size = p.pdf_style.font_size or 0
            if size <= 0 or p.vertical:
                continue
            b = p.box
            # Must be a single-line title lying cleanly inside this source line.
            if (b.y2 - b.y) > size * 1.85:
                continue
            if b.x >= lx0 - 1.5 and b.x2 <= lx1 + 1.5 and b.y >= ly0 - 2.5 and b.y2 <= ly1 + 2.5:
                candidates.append(p)
        if len(candidates) < 2:
            continue
        # Group by xobj_id and matching font size, then check contiguous horizontal gaps.
        candidates.sort(key=lambda p: p.box.x)
        base = candidates[0]
        base_size = base.pdf_style.font_size or 0
        if any(p.xobj_id != base.xobj_id or abs((p.pdf_style.font_size or 0) - base_size) > 0.6 for p in candidates):
            continue
        max_gap = min(base_size * 1.1, 12.0)
        if any(
            (b.box.x - a.box.x2) > max_gap or (a.box.x2 - b.box.x) > base_size * 0.5
            for a, b in zip(candidates, candidates[1:])
        ):
            continue
        from linguafloat.document_scientific import composition_chars
        translated = any(
            part.pdf_same_style_unicode_characters is not None
            for p in candidates for part in p.pdf_paragraph_composition
        )
        if not translated:
            # Verify overlapping title boxes never duplicate the same underlying PdfCharacter.
            all_chars = [c for p in candidates for part in p.pdf_paragraph_composition for c in composition_chars(part)]
            if len(all_chars) != len({id(c) for c in all_chars}):
                continue
        # Preserve leftmost paragraph as carrier and merge compositions in left-to-right order.
        carrier = candidates[0]
        carrier.box = union([p.box for p in candidates])
        if translated:
            merged_comp = []
            for idx, p in enumerate(candidates):
                parts = list(p.pdf_paragraph_composition)
                if idx > 0 and merged_comp and parts:
                    prev_run = merged_comp[-1].pdf_same_style_unicode_characters
                    cur_run = parts[0].pdf_same_style_unicode_characters
                    if prev_run and cur_run:
                        pt, ct = prev_run.unicode or "", cur_run.unicode or ""
                        gap = p.box.x - candidates[idx - 1].box.x2
                        if (gap > base_size * 0.15 and pt and ct
                                and not pt.endswith(" ") and not ct.startswith(" ")
                                and not (re.search(r"[\u3400-\u9fff]$", pt) and re.search(r"^[\u3400-\u9fff]", ct))):
                            prev_run.unicode = pt + " "
                merged_comp.extend(parts)
            carrier.pdf_paragraph_composition = merged_comp
            carrier.unicode = "".join(
                part.pdf_same_style_unicode_characters.unicode
                if part.pdf_same_style_unicode_characters
                else "".join(c.char_unicode or "" for c in composition_chars(part))
                for part in carrier.pdf_paragraph_composition
            )
        else:
            carrier.pdf_paragraph_composition = [part for p in candidates for part in p.pdf_paragraph_composition]
            joined_parts = []
            for idx, p in enumerate(candidates):
                piece = p.unicode or ""
                if idx > 0 and joined_parts and not joined_parts[-1].endswith(" ") and not piece.startswith(" "):
                    gap = p.box.x - candidates[idx - 1].box.x2
                    if gap > base_size * 0.15:
                        joined_parts.append(" ")
                joined_parts.append(piece)
            carrier.unicode = "".join(joined_parts)
        drop_ids = {id(p) for p in candidates[1:]}
        page.pdf_paragraph[:] = [p for p in page.pdf_paragraph if id(p) not in drop_ids]
        consumed.update(drop_ids)
        consumed.add(id(carrier))
        changes.append(dict(kind="joined_single_line_title", count=len(candidates),
                            box=[carrier.box.x, carrier.box.y, carrier.box.x2, carrier.box.y2]))
    return changes


def join_fragmented_paragraphs(page, words=(), source_characters=()):
    """Join a wide body block with fragments of the same detected source line.

    A source word crossing a tiny false heading is required. Ordinary adjacent
    paragraphs, true headings, captions and separate columns are not merged.
    """
    from babeldoc.format.pdf.document_il import Box
    from linguafloat.document_scientific import composition_chars
    changes = []
    for carrier in list(page.pdf_paragraph):
        if carrier not in page.pdf_paragraph or carrier.layout_label != "plain text" or not carrier.box or not carrier.pdf_style:
            continue
        size = carrier.pdf_style.font_size or 0
        b = carrier.box
        if not size or b.x2-b.x < 12*size or b.y2-b.y < 2*size:
            continue
        group = [p for p in page.pdf_paragraph if p.box and p.pdf_style
                 and p.layout_label in {"plain text", "title"}
                 and abs((p.pdf_style.font_size or 0)-size) < .6
                 and p.xobj_id == carrier.xobj_id
                 and b.x-.5 <= p.box.x and p.box.x2 <= b.x2+.5
                 and abs(p.box.y2-b.y2) < size*1.3
                 and (p is carrier or p.box.y2-p.box.y < size*1.6)]
        if len(group) < 3:
            continue
        false_titles = [p for p in group if p.layout_label == "title" and re.fullmatch(r"[A-Za-z]{1,3}", (p.unicode or "").strip())]
        linked_titles = [p for p in false_titles if any(re.fullmatch(r"[A-Za-z][A-Za-z-]+", w)
                         and wb[0] < p.box.x-.1 and wb[2] >= p.box.x2-1
                         and wb[1] < p.box.y2 and wb[3] > p.box.y for w, wb in words)]
        if not linked_titles or carrier.layout_id is None:
            continue
        group = [p for p in group if p in linked_titles or (p.layout_label == "plain text" and p.layout_id == carrier.layout_id)]
        if len(group) < 3:
            continue
        # Preserve the original content-stream order (the wide tail begins at
        # the end of the same line, despite having the leftmost paragraph box).
        group.sort(key=lambda p: (p.render_order if p.render_order is not None else page.pdf_paragraph.index(p)))
        translated = any(part.pdf_same_style_unicode_characters and re.search(r"[\u4e00-\u9fff]", part.pdf_same_style_unicode_characters.unicode or "")
                         for p in group for part in p.pdf_paragraph_composition)
        removed = []
        if translated and source_characters:
            for word, wb in words:
                if not re.fullmatch(r"[A-Za-z][A-Za-z-]+", word):
                    continue
                original = [c for c in source_characters if c.xobj_id == carrier.xobj_id
                            and owns(Box(*wb), c) and (c.char_unicode or "").strip()]
                if "".join(c.char_unicode or "" for c in sorted(original, key=lambda c: c.box.x)) != word:
                    continue
                owners = {}
                for char in original:
                    candidates = [p for p in group if owns(p.box, char)]
                    if candidates:
                        owner = min(candidates, key=lambda p: (p.box.x2-p.box.x)*(p.box.y2-p.box.y))
                        owners.setdefault(id(owner), []).append(char)
                if len(owners) < 2:
                    continue
                for p in group:
                    chars = owners.get(id(p), [])
                    token = "".join(c.char_unicode or "" for c in sorted(chars, key=lambda c: c.box.x))
                    if not token or token == word:
                        continue
                    for part in list(p.pdf_paragraph_composition):
                        run = part.pdf_same_style_unicode_characters
                        if run:
                            text = run.unicode or ""
                            cleaned = re.sub(r"^"+re.escape(token)+r"(?![A-Za-z])", "", text)
                            cleaned = re.sub(r"(?<![A-Za-z])"+re.escape(token)+r"$", "", cleaned)
                            if cleaned != text:
                                run.unicode = cleaned
                                removed.append(token)
                        elif not part.pdf_formula and len(token) <= 3 and "".join(c.char_unicode or "" for c in composition_chars(part)).strip() == token:
                            p.pdf_paragraph_composition.remove(part)
                            removed.append(token)
        carrier.box = union([p.box for p in group])
        carrier.pdf_paragraph_composition = [part for p in group for part in p.pdf_paragraph_composition]
        if translated:
            carrier.unicode = "".join(part.pdf_same_style_unicode_characters.unicode if part.pdf_same_style_unicode_characters
                                      else "".join(c.char_unicode or "" for c in composition_chars(part))
                                      for part in carrier.pdf_paragraph_composition)
        else:
            carrier.unicode = "".join(p.unicode or "" for p in group)
        for p in group:
            if p is not carrier:
                page.pdf_paragraph.remove(p)
        changes.append(dict(kind="joined_source_fragments", count=len(group), removed_fragments=removed))
    return changes


def _rule_symbol(page, rule):
    """Require an isolated italic/math glyph and a short, aligned source rule."""
    from linguafloat.document_scientific import composition_chars
    fonts = {font.font_id: font.name or "" for font in page.pdf_font}
    for obj in page.pdf_xobject:
        if obj.xobj_id == rule.xobj_id:
            fonts.update({font.font_id: font.name or "" for font in obj.pdf_font})
    matches = []
    b = rule.box
    for paragraph in page.pdf_paragraph:
        if paragraph.xobj_id != rule.xobj_id:
            continue
        chars = [c for part in paragraph.pdf_paragraph_composition for c in composition_chars(part)
                 if (c.char_unicode or "").strip() and box_of(c)]
        for part in paragraph.pdf_paragraph_composition:
            if part.pdf_formula:
                continue
            for char in composition_chars(part):
                c = box_of(char)
                style = char.pdf_style
                if not c or not style or not re.fullmatch(r"[A-Za-zα-ωΑ-Ω]", char.char_unicode or ""):
                    continue
                if not re.search(r"italic|regita|oblique|math|symbol|cmsy|cmmi", fonts.get(style.font_id, ""), re.I):
                    continue
                size = style.font_size or 0
                if (not size or abs(b.x-c.x) > .8 or abs(b.x2-c.x2) > .8
                        or min(abs(b.y-c.y), abs(b.y-c.y2)) > size*.3):
                    continue
                if any(other is not char and abs((box_of(other).y+box_of(other).y2-c.y-c.y2)/2) < size*.3
                       and min(abs(box_of(other).x-c.x2), abs(box_of(other).x2-c.x)) < size*.14
                       for other in chars):
                    continue
                matches.append((paragraph, part, char))
    return matches[0] if len(matches) == 1 else None


def attach_formula_rules(page):
    """Give verified fractions and variable accents one geometry owner."""
    from linguafloat.document_scientific import merge_formula_runs
    from babeldoc.format.pdf.document_il import PdfFormula, PdfParagraphComposition
    formulas = []
    for paragraph in page.pdf_paragraph:
        size = paragraph.pdf_style.font_size if paragraph.pdf_style else 0
        paragraph.pdf_paragraph_composition = merge_formula_runs(paragraph.pdf_paragraph_composition, size)
        formulas.extend((part.pdf_formula, paragraph.xobj_id) for part in paragraph.pdf_paragraph_composition if part.pdf_formula)
    attached = 0
    for curve in list(getattr(page, "pdf_curve", [])):
        b = curve.box
        if not b or b.x2-b.x < 2 or b.y2-b.y > .8:
            continue
        matches = []
        for formula, xobj_id in formulas:
            if getattr(formula, '_lf_caption_marker', False):
                continue
            if curve.xobj_id != xobj_id:
                continue
            f = formula.box
            if not f:
                continue
            text = "".join(c.char_unicode or "" for c in formula.pdf_character).strip()
            if (re.fullmatch(r"[A-Za-zα-ωΑ-Ω]", text) and abs(f.x-b.x)<.8 and abs(f.x2-b.x2)<.8
                    and min(abs(f.y-b.y), abs(f.y2-b.y)) < max(1, (f.y2-f.y)*.3)):
                matches.append(formula)
                continue
            # Case 3: Square-root vinculum (horizontal overbar extending right from √ over radicand).
            # Checked before Case 2 because vinculum can sit up to 2.5pt above √/radicand top or extend slightly right.
            if f.x - .5 <= b.x and b.x2 <= f.x2 + 2.5 and f.y < b.y <= f.y2 + 2.5:
                radicals = [
                    box_of(c) for c in formula.pdf_character
                    if (c.char_unicode or "") == "\u221a" and box_of(c) is not None
                ]
                if radicals and any(
                    abs(rb.x2 - b.x) <= 2.5
                    and rb.y < b.y <= rb.y2 + 2.5
                    for rb in radicals
                ):
                    radicand = [
                        box_of(c) for c in formula.pdf_character
                        if (c.char_unicode or "").strip() and (c.char_unicode or "") != "\u221a"
                        and box_of(c) is not None
                        and b.x - 1.0 <= (box_of(c).x + box_of(c).x2) / 2 <= b.x2 + 1.0
                    ]
                    if radicand and all(c.y2 <= b.y + 2.0 for c in radicand):
                        matches.append(formula)
                        continue
            if not (f.x-.5 <= b.x and b.x2 <= f.x2+.5 and f.y < b.y < f.y2):
                continue
            chars = [box_of(c) for c in formula.pdf_character if (c.char_unicode or "").strip()
                     and box_of(c) and b.x <= (box_of(c).x+box_of(c).x2)/2 <= b.x2]
            if any(c.y >= b.y-.15 for c in chars) and any(c.y2 <= b.y+.15 for c in chars):
                matches.append(formula)
        if not matches:
            candidate = _rule_symbol(page, curve)
            if candidate:
                from linguafloat.document_scientific import composition_chars
                paragraph, part, char = candidate
                formula = PdfFormula(box=union([box_of(char)]), pdf_character=[char],
                                     x_offset=0, y_offset=0, x_advance=0)
                parts = [PdfParagraphComposition(pdf_formula=formula) if c is char
                         else PdfParagraphComposition(pdf_character=c) for c in composition_chars(part)]
                index = paragraph.pdf_paragraph_composition.index(part)
                paragraph.pdf_paragraph_composition[index:index+1] = parts
                formulas.append((formula, paragraph.xobj_id))
                matches.append(formula)
        if len(matches) == 1:
            formula = matches[0]
            if curve not in formula.pdf_curve:
                formula.pdf_curve.append(curve)
            formula.box = union([formula.box, b])
            page.pdf_curve.remove(curve)
            attached += 1
    return attached


def preserve_symbol_labels(page, source_characters):
    """Keep nonlinguistic figure labels in their exact source glyph positions."""
    from babeldoc.format.pdf.document_il import PdfFormula, PdfParagraphComposition
    from linguafloat.document_scientific import composition_chars
    count = 0
    for paragraph in page.pdf_paragraph:
        if paragraph.layout_label != "fallback_line" or not paragraph.box:
            continue
        text = re.sub(r"<[^>]+>|\{v\d+\}", "", paragraph.unicode or "")
        if re.search(r"[\u4e00-\u9fff]|[A-Za-z]{3,}", text):
            continue
        chars = [c for c in source_characters if c.xobj_id == paragraph.xobj_id and owns(paragraph.box, c)]
        source_text = "".join(c.char_unicode or "" for c in chars)
        if not chars or re.search(r"[a-z]{3,}", source_text):
            continue
        # A crop can intersect adjacent labels; reject rather than absorb them.
        if any(box_of(c).x < paragraph.box.x-1 or box_of(c).x2 > paragraph.box.x2+1 for c in chars):
            continue
        formulas = [p.pdf_formula for p in paragraph.pdf_paragraph_composition if p.pdf_formula]
        selected = {(c.render_order, c.pdf_character_id, c.xobj_id) for c in chars}
        if any((c.render_order, c.pdf_character_id, c.xobj_id) not in selected
               for part in paragraph.pdf_paragraph_composition for c in composition_chars(part)
               if (c.char_unicode or "").strip()):
            continue
        formula = PdfFormula(box=union([box_of(c) for c in chars]), pdf_character=copy.deepcopy(chars),
                             pdf_curve=[c for f in formulas for c in f.pdf_curve],
                             pdf_form=[f for original in formulas for f in original.pdf_form],
                             x_offset=0, y_offset=0, x_advance=0)
        paragraph.pdf_paragraph_composition = [PdfParagraphComposition(pdf_formula=formula)]
        paragraph.unicode = source_text
        count += 1
    return count


def restore_reference_styles(page, source_characters):
    """A reference must inherit its body font, not the nearby References heading."""
    count = 0
    for paragraph in page.pdf_paragraph:
        if paragraph.layout_label != "reference" or not paragraph.box or not paragraph.pdf_style:
            continue
        chars = [c for c in source_characters if c.xobj_id == paragraph.xobj_id and c.pdf_style and owns(paragraph.box, c)
                 and (c.char_unicode or "").strip()]
        if len(chars) < 10:
            continue
        fonts = Counter((c.pdf_style.font_id, c.pdf_style.font_size) for c in chars)
        dominant, number = fonts.most_common(1)[0]
        if number < len(chars)*.7 or dominant == (paragraph.pdf_style.font_id, paragraph.pdf_style.font_size):
            continue
        style = next(c.pdf_style for c in chars if (c.pdf_style.font_id, c.pdf_style.font_size) == dominant)
        paragraph.pdf_style = copy.deepcopy(style)
        for part in paragraph.pdf_paragraph_composition:
            if part.pdf_same_style_unicode_characters:
                part.pdf_same_style_unicode_characters.pdf_style = copy.deepcopy(style)
        count += 1
    return count


def _rebuild_paragraph_unicode(paragraph):
    from babeldoc.format.pdf.document_il.utils.layout_helper import get_char_unicode_string
    from linguafloat.document_scientific import composition_chars
    chars = [c for pt in paragraph.pdf_paragraph_composition for c in composition_chars(pt)]
    return get_char_unicode_string(chars)


def restore_lost_brackets(page, protected_areas=()):
    """把被旁边“公式编号”区域抢走的右括号放回正文行，如“Eqs. (3.9) and (3.10|) cor-”。

    留在页面上的括号会原样画出，压住译文。只认：紧贴正文同字体字符，且该行正好缺这个右括号。
    """
    from babeldoc.format.pdf.document_il import Box
    from linguafloat.document_scientific import composition_chars
    crop = getattr(page, "cropbox", None) or getattr(page, "mediabox", None)
    height = crop.box.y2-crop.box.y if crop and crop.box else 0
    areas = [Box(*protected_pdf_box(a, height)) for a in protected_areas]
    changes = []
    for orphan in list(getattr(page, "pdf_character", None) or ()):
        opening = {")": "(", "]": "["}.get(orphan.char_unicode or "")
        if not opening or not orphan.box or not orphan.pdf_style or orphan.vertical or any(owns(a, orphan) for a in areas):
            continue
        size = orphan.pdf_style.font_size or 9
        homes = []
        for paragraph in page.pdf_paragraph:
            if paragraph.vertical or not paragraph.box or paragraph.layout_label not in {
                    "plain text", "title", "figure_caption", "table_caption"}:
                continue
            line = sorted(((c, run, part) for part in paragraph.pdf_paragraph_composition
                           for run in (part.pdf_line, part.pdf_same_style_characters) if run
                           for c in run.pdf_character if c.box and c.pdf_style and (c.char_unicode or "").strip()
                           and abs(c.box.y+c.box.y2-orphan.box.y-orphan.box.y2) <= size*.7),
                          key=lambda item: item[0].box.x)
            before = [item for item in line if item[0].box.x < orphan.box.x]
            if not before:
                continue
            last, run, _ = before[-1]
            text = "".join(c.char_unicode for c, _, _ in before)
            whole = "".join(c.char_unicode for c, _, _ in line)
            if (last.xobj_id == orphan.xobj_id and last.pdf_style.font_id == orphan.pdf_style.font_id
                    and abs((last.pdf_style.font_size or 0)-size) <= .25
                    and -size*.25 <= orphan.box.x-last.box.x2 <= size*.2
                    and text.count(opening) == text.count(orphan.char_unicode)+1
                    and whole.count(opening) == whole.count(orphan.char_unicode)+1):
                homes.append((paragraph, run, last))
        if len(homes) != 1:
            continue
        paragraph, run, last = homes[0]
        chars = list(run.pdf_character)
        at = next(i for i, c in enumerate(chars) if c is last)+1
        run.pdf_character = chars[:at]+[orphan]+chars[at:]
        run.box = union([run.box, orphan.box]) if run.box else orphan.box
        paragraph.box = union([paragraph.box, orphan.box])
        paragraph.unicode = _rebuild_paragraph_unicode(paragraph)
        page.pdf_character[:] = [c for c in page.pdf_character if c is not orphan]
        changes.append(dict(kind="lost_bracket", text=orphan.char_unicode))
    return changes


def repair_edge_clipped_words(page, protected_areas=()):
    """Absorb same-baseline orphan edge letters (from pdf_character or tiny fallback_line siblings)
    sliced off by tight DocLayout boxes (e.g. In|stitute, Sc|hool, an|d, Kingdo|m)."""
    if not getattr(page, "pdf_paragraph", None):
        return []
    from babeldoc.format.pdf.document_il import Box, PdfParagraphComposition, PdfSameStyleCharacters
    from linguafloat.document_scientific import composition_chars
    protected_boxes = []
    if protected_areas:
        crop = getattr(page, "cropbox", None) or getattr(page, "mediabox", None)
        height = (crop.box.y2 - crop.box.y) if (crop and crop.box) else 0.0
        for area in protected_areas:
            protected_boxes.append(Box(*protected_pdf_box(area, height)))
    orphans = list(getattr(page, "pdf_character", None) or ())
    # Also harvest tiny 1-3 ASCII-letter fallback_line paragraphs that DocLayout clipped off line edges.
    fallback_paras = {}
    fallback_chars = []
    for p in page.pdf_paragraph:
        if p.layout_label != "fallback_line" or p.vertical or not p.box:
            continue
        if any(pt.pdf_formula for pt in p.pdf_paragraph_composition):
            continue
        p_chars = [c for pt in p.pdf_paragraph_composition for c in composition_chars(pt)
                   if (c.char_unicode or "").strip()]
        if not (1 <= len(p_chars) <= 3):
            continue
        if all(c.box is not None and c.pdf_style is not None and re.fullmatch(r"[A-Za-z]", c.char_unicode or "") for c in p_chars):
            if protected_boxes and any(owns(pb, c) for pb in protected_boxes for c in p_chars):
                continue
            fallback_paras[id(p)] = (p, p_chars)
            for c in p_chars:
                fallback_chars.append((c, id(p)))
    para_boxes = [p.box for p in page.pdf_paragraph if p.box is not None and id(p) not in fallback_paras]
    eligible = [
        (c, None) for c in orphans
        if c.box is not None and c.pdf_style is not None
        and (c.char_unicode or "") and re.fullmatch(r"[A-Za-z]", c.char_unicode)
        and not (protected_boxes and any(owns(pb, c) for pb in protected_boxes))
    ] + fallback_chars
    if not eligible:
        return []
    claimed = set()
    claimed_fb_paras = set()
    changes = []
    max_edge_chars = 6

    def _commit_edge(raw_hits):
        """Commit contiguous edge hits atomically so no fallback_line is ever partially split or double-owned."""
        hit_ids_by_fb = {}
        for hit, fb_id in raw_hits:
            if fb_id is not None:
                hit_ids_by_fb.setdefault(fb_id, set()).add(id(hit))
        incomplete_fbs = {
            fb_id for fb_id, ids in hit_ids_by_fb.items()
            if not all(id(c) in ids for c in fallback_paras[fb_id][1])
        }
        committed = []
        for hit, fb_id in raw_hits:
            if fb_id in incomplete_fbs:
                break
            committed.append((hit, fb_id))
        for hit, fb_id in committed:
            claimed.add(id(hit))
            if fb_id is not None:
                claimed_fb_paras.add(fb_id)
        return [hit for hit, _ in committed]
    for paragraph in page.pdf_paragraph:
        if (paragraph.vertical or not paragraph.box
                or id(paragraph) in fallback_paras
                or paragraph.layout_label not in {"plain text", "title", "figure_caption", "table_caption"}):
            continue
        parts = paragraph.pdf_paragraph_composition
        if not parts:
            continue
        # Group non-formula parts into visual baselines
        lines = []
        for part in parts:
            if part.pdf_formula:
                continue
            chars = composition_chars(part)
            non_ws = [c for c in chars if (c.char_unicode or "").strip() and c.box is not None and c.pdf_style is not None]
            if not non_ws:
                continue
            for c in non_ws:
                cy = (c.box.y + c.box.y2) / 2
                for ln in lines:
                    if abs(ln["cy"] - cy) <= max(2.5, (c.pdf_style.font_size or 9) * 0.35):
                        ln["chars"].append((part, c))
                        break
                else:
                    lines.append({"cy": cy, "chars": [(part, c)]})
        if not lines:
            continue
        p_changed = False
        for ln in lines:
            ln["chars"].sort(key=lambda item: item[1].box.x)
            left_part, left_c = ln["chars"][0]
            right_part, right_c = ln["chars"][-1]
            # Absorb left-clipped intra-word prefix (strict intra-word kerning <= 0.20*fsize, never across spaces)
            if re.fullmatch(r"[A-Za-z]", left_c.char_unicode or ""):
                anchor = left_c
                raw_prefix = []
                tentative = set()
                while len(raw_prefix) < max_edge_chars:
                    fsize = anchor.pdf_style.font_size or 9.0
                    cands = [
                        (o, fb_id) for o, fb_id in eligible
                        if id(o) not in claimed and id(o) not in tentative
                        and o.xobj_id == anchor.xobj_id
                        and o.pdf_style.font_id == anchor.pdf_style.font_id
                        and abs((o.pdf_style.font_size or 0) - fsize) <= 0.25
                        and abs((o.box.y + o.box.y2) / 2 - (anchor.box.y + anchor.box.y2) / 2) <= fsize * 0.35
                        and -fsize * 0.25 <= anchor.box.x - o.box.x2 <= fsize * 0.20
                        and not any(pb is not paragraph.box and owns(pb, o) for pb in para_boxes)
                    ]
                    if len(cands) != 1:
                        break
                    hit, fb_id = cands[0]
                    tentative.add(id(hit))
                    raw_prefix.append((hit, fb_id))
                    anchor = hit
                prefix = _commit_edge(raw_prefix)
                if prefix:
                    prefix.reverse()
                    field = "pdf_line" if left_part.pdf_line else ("pdf_same_style_characters" if left_part.pdf_same_style_characters else None)
                    if field:
                        run = getattr(left_part, field)
                        rchars = list(run.pdf_character)
                        pos = rchars.index(left_c) if left_c in rchars else 0
                        run.pdf_character = rchars[:pos] + prefix + rchars[pos:]
                        run.box = union([c.box for c in run.pdf_character])
                    else:
                        new_part = PdfParagraphComposition(pdf_same_style_characters=PdfSameStyleCharacters(
                            box=union([c.box for c in prefix]), pdf_style=copy.copy(prefix[0].pdf_style), pdf_character=prefix))
                        parts.insert(parts.index(left_part), new_part)
                    p_changed = True
                    changes.append(dict(kind="edge_clipped_prefix", text="".join(c.char_unicode for c in prefix)))
            # Absorb right-clipped intra-word suffix (strict intra-word kerning <= 0.20*fsize, never across spaces)
            if re.fullmatch(r"[A-Za-z]", right_c.char_unicode or ""):
                anchor = right_c
                raw_suffix = []
                tentative = set()
                while len(raw_suffix) < max_edge_chars:
                    fsize = anchor.pdf_style.font_size or 9.0
                    cands = [
                        (o, fb_id) for o, fb_id in eligible
                        if id(o) not in claimed and id(o) not in tentative
                        and o.xobj_id == anchor.xobj_id
                        and o.pdf_style.font_id == anchor.pdf_style.font_id
                        and abs((o.pdf_style.font_size or 0) - fsize) <= 0.25
                        and abs((o.box.y + o.box.y2) / 2 - (anchor.box.y + anchor.box.y2) / 2) <= fsize * 0.35
                        and -fsize * 0.25 <= o.box.x - anchor.box.x2 <= fsize * 0.20
                        and not any(pb is not paragraph.box and owns(pb, o) for pb in para_boxes)
                    ]
                    if len(cands) != 1:
                        break
                    hit, fb_id = cands[0]
                    tentative.add(id(hit))
                    raw_suffix.append((hit, fb_id))
                    anchor = hit
                suffix = _commit_edge(raw_suffix)
                if suffix:
                    field = "pdf_line" if right_part.pdf_line else ("pdf_same_style_characters" if right_part.pdf_same_style_characters else None)
                    if field:
                        run = getattr(right_part, field)
                        rchars = list(run.pdf_character)
                        pos = (rchars.index(right_c) + 1) if right_c in rchars else len(rchars)
                        run.pdf_character = rchars[:pos] + suffix + rchars[pos:]
                        run.box = union([c.box for c in run.pdf_character])
                    else:
                        pos = parts.index(right_part) + 1
                        new_part = PdfParagraphComposition(pdf_same_style_characters=PdfSameStyleCharacters(
                            box=union([c.box for c in suffix]), pdf_style=copy.copy(suffix[0].pdf_style), pdf_character=suffix))
                        parts.insert(pos, new_part)
                    p_changed = True
                    changes.append(dict(kind="edge_clipped_suffix", text="".join(c.char_unicode for c in suffix)))
        if p_changed:
            all_chars = [c for pt in parts for c in composition_chars(pt) if c.box is not None]
            if all_chars:
                paragraph.box = union([paragraph.box, *[c.box for c in all_chars]])
            paragraph.unicode = _rebuild_paragraph_unicode(paragraph)
    if claimed:
        if getattr(page, "pdf_character", None):
            page.pdf_character[:] = [c for c in page.pdf_character if id(c) not in claimed]
        if claimed_fb_paras:
            fully_claimed = {
                fb_id for fb_id in claimed_fb_paras
                if all(id(c) in claimed for c in fallback_paras[fb_id][1])
            }
            if fully_claimed:
                page.pdf_paragraph[:] = [p for p in page.pdf_paragraph if id(p) not in fully_claimed]
    return changes


_DIACRITIC_COMBINE = {
    "\u00a8": {"a": "ä", "e": "ë", "i": "ï", "\u0131": "ï", "o": "ö", "u": "ü", "y": "ÿ",
               "A": "Ä", "E": "Ë", "I": "Ï", "O": "Ö", "U": "Ü"},
    "\u00b4": {"a": "á", "e": "é", "i": "í", "\u0131": "í", "o": "ó", "u": "ú", "y": "ý",
               "c": "ć", "n": "ń", "s": "ś", "z": "ź",
               "A": "Á", "E": "É", "I": "Í", "O": "Ó", "U": "Ú", "Y": "Ý", "C": "Ć"},
    "\u00b8": {"c": "ç", "C": "Ç", "s": "ş", "S": "Ş"},
    "\u02c7": {"c": "č", "e": "ě", "n": "ň", "r": "ř", "s": "š", "z": "ž",
               "C": "Č", "E": "Ě", "N": "Ň", "R": "Ř", "S": "Š", "Z": "Ž"},
}


def normalize_spacing_diacritics(page):
    """Compose LaTeX overprinted spacing diacritics (¨u->ü, ´a->á, ´ı->í, ¸c->ç) in prose runs."""
    count = 0
    for paragraph in getattr(page, "pdf_paragraph", None) or ():
        if paragraph.vertical:
            continue
        changed = False
        for part in paragraph.pdf_paragraph_composition:
            if part.pdf_formula:
                continue
            field = "pdf_line" if part.pdf_line else ("pdf_same_style_characters" if part.pdf_same_style_characters else None)
            if not field:
                continue
            run = getattr(part, field)
            chars = list(run.pdf_character)
            if not any((c.char_unicode or "") in _DIACRITIC_COMBINE for c in chars):
                continue
            out = []
            i = 0
            while i < len(chars):
                ch = chars[i]
                u = ch.char_unicode or ""
                if u in _DIACRITIC_COMBINE and i + 1 < len(chars):
                    nxt = chars[i + 1]
                    nu = nxt.char_unicode or ""
                    composed = _DIACRITIC_COMBINE[u].get(nu)
                    if composed and ch.box and nxt.box:
                        nw = max(1.0, nxt.box.x2 - nxt.box.x)
                        fsize = (nxt.pdf_style.font_size if nxt.pdf_style and nxt.pdf_style.font_size else 9.0)
                        dx = abs((ch.box.x + ch.box.x2) / 2 - (nxt.box.x + nxt.box.x2) / 2)
                        dy = abs((ch.box.y + ch.box.y2) / 2 - (nxt.box.y + nxt.box.y2) / 2)
                        # Confirm tight spatial overprint on same baseline.
                        if dx <= max(2.5, nw * 0.75) and dy <= fsize * 1.2:
                            merged = copy.copy(nxt)
                            merged.char_unicode = composed
                            merged.box = union([ch.box, nxt.box])
                            out.append(merged)
                            changed = True
                            count += 1
                            i += 2
                            continue
                out.append(ch)
                i += 1
            if len(out) != len(chars):
                run.pdf_character = out
                if out:
                    run.box = union([c.box for c in out if c.box is not None])
        if changed:
            paragraph.unicode = _rebuild_paragraph_unicode(paragraph)
    return count


def compose_spacing_diacritics(text):
    """原稿逐字提取的“Cr´epieux”合成“Crépieux”；单独的重音符号不动。"""
    return re.sub(r"(?<![\d\s])([%s])(\w)" % "".join(_DIACRITIC_COMBINE),
                  lambda m: _DIACRITIC_COMBINE[m[1]].get(m[2], m[0]), text)


def _prose_glyphs(paragraph):
    """段落的可见原稿字符；竖排或缺少位置信息的段落返回空表。"""
    from linguafloat.document_scientific import composition_chars
    parts = paragraph.pdf_paragraph_composition
    if paragraph.vertical or not paragraph.box or not parts:
        return []
    chars = [c for part in parts for c in composition_chars(part) if (c.char_unicode or "").strip()]
    return chars if all(c.box and c.pdf_style for c in chars) else []


def _same_type(a, b):
    return (a.xobj_id == b.xobj_id and a.pdf_style.font_id == b.pdf_style.font_id
            and abs((a.pdf_style.font_size or 0) - (b.pdf_style.font_size or 0)) <= .25)


def join_clipped_line_heads(page):
    """版面框切在词中时，把行首的残段并回同一行，如“ICN2 - Insti|tut Catala”。"""
    changes = []
    for head in [p for p in page.pdf_paragraph if p.layout_label == "fallback_line"]:
        left = _prose_glyphs(head)
        if len(left) < 4 or any(part.pdf_formula for part in head.pdf_paragraph_composition):
            continue
        last, size = left[-1], left[-1].pdf_style.font_size or 9
        if not last.char_unicode.isalpha() or any(abs(c.box.y - last.box.y) > size * .5 for c in left):
            continue
        hits = []
        for body in page.pdf_paragraph:
            right = _prose_glyphs(body) if body is not head and body.layout_label in ("plain text", "title") else []
            if (right and right[0].char_unicode.isalpha() and _same_type(last, right[0])
                    and abs(right[0].box.y - last.box.y) < size * .35
                    and -size * .25 <= right[0].box.x - last.box.x2 <= size * .2):
                hits.append(body)
        if len(hits) != 1:
            continue
        body = hits[0]
        body.pdf_paragraph_composition = [*head.pdf_paragraph_composition, *body.pdf_paragraph_composition]
        body.box = union([head.box, body.box])
        body.unicode = _rebuild_paragraph_unicode(body)
        page.pdf_paragraph[:] = [p for p in page.pdf_paragraph if p is not head]
        changes.append(dict(kind="clipped_line_head", text="".join(c.char_unicode for c in left)[:40]))
    return changes


def join_hyphenated_paragraphs(page):
    """单词被断在两个段落之间时接回来；同一栏里误拆的段落整段并回，换栏的只接单词。"""
    from linguafloat.document_scientific import composition_chars, page_words
    changes, known = [], page_words(page)
    for left in list(page.pdf_paragraph):
        if left.layout_label != "plain text" or not any(left is p for p in page.pdf_paragraph):
            continue
        a = _prose_glyphs(left)
        if len(a) < 40 or a[-1].char_unicode not in "-\xad\u2010" or not left.pdf_style:
            continue
        tail = re.search(r"[A-Za-z]{2,}$", "".join(c.char_unicode for c in a[:-1] if len(c.char_unicode) == 1))
        size = a[-1].pdf_style.font_size or 9
        if not tail or not _same_type(a[-1], a[-2]):
            continue
        below, across = [], []
        for right in page.pdf_paragraph:
            if right is left or right.layout_label != "plain text":
                continue
            b = _prose_glyphs(right)
            if not b or not b[0].char_unicode.islower() or not _same_type(a[-1], b[0]):
                continue
            if (abs(right.box.x - left.box.x) < size * 1.5 and 0 < a[-1].box.y - b[0].box.y < size * 2):
                below.append((right, b))
            elif right.box.x >= left.box.x2 - 1:
                across.append((right, b))
        # 换栏时只认右栏最靠上的那一段。
        found = below or [r for r in across if r[0].box.y2 >= max(q[0].box.y2 for q in across) - .1]
        if len(found) != 1:
            continue
        right, b = found[0]
        moved = []
        for c in b:
            if (not re.fullmatch(r"[A-Za-z\ufb00-\ufb04]+", c.char_unicode) or not _same_type(c, b[0])
                    or abs(c.box.y - b[0].box.y) > size * .35 or moved and c.box.x - moved[-1].box.x2 > size * .15):
                break
            moved.append(c)
        word = tail[0] + unicodedata.normalize("NFKC", "".join(c.char_unicode for c in moved))
        part = left.pdf_paragraph_composition[-1]
        run = part.pdf_line or part.pdf_same_style_characters
        # 本页别处出现过完整的词才能确定连字符是断词用的；换栏时没有把握就不动。
        whole = word.lower() in known
        if not moved or not run or not any(c is a[-1] for c in run.pdf_character) or not (whole or below):
            continue
        ids, x = {id(c) for c in moved}, a[-1].box.x if whole else a[-1].box.x2
        kept = [c for c in run.pdf_character if not (whole and c is a[-1])]
        while kept and not (kept[-1].char_unicode or "").strip():
            kept.pop()
        for c in moved:
            c = copy.copy(c)
            width = c.box.x2 - c.box.x
            c.box = copy.copy(c.box)
            c.box.x, c.box.x2, c.box.y, c.box.y2 = x, x + width, a[-2].box.y, a[-2].box.y + c.box.y2 - c.box.y
            c.visual_bbox = None
            x += width
            kept.append(c)
        run.pdf_character = kept
        rest = []
        for piece in right.pdf_paragraph_composition:
            source = piece.pdf_line or piece.pdf_formula or piece.pdf_same_style_characters
            if source and any(id(c) in ids for c in source.pdf_character):
                source.pdf_character = [c for c in source.pdf_character if id(c) not in ids]
                while not below and source.pdf_character and not (source.pdf_character[0].char_unicode or "").strip():
                    source.pdf_character.pop(0)
            if composition_chars(piece):
                rest.append(piece)
        right.pdf_paragraph_composition = rest
        if below:
            left.pdf_paragraph_composition = [*left.pdf_paragraph_composition, *rest]
            left.box = union([left.box, right.box])
        if below or not rest:
            page.pdf_paragraph[:] = [p for p in page.pdf_paragraph if p is not right]
        else:
            right.unicode = _rebuild_paragraph_unicode(right)
        left.unicode = _rebuild_paragraph_unicode(left)
        changes.append(dict(kind="hyphenated_paragraphs", text=word, merged=bool(below)))
    return changes


def drop_false_spaces(page):
    """删掉词中、数字中和化学式中的假空格，如 90 0 0 0、wi l l、Nb 2 Fe B 2。

    有的 PDF 在相邻字形之间写入空格字符，前后两个字其实紧挨着。真正的词距不小于
    字号的 0.12 倍，因此只删两侧都是字母或数字、间距不到 0.06 倍的空格。
    """
    count = 0
    for paragraph in getattr(page, "pdf_paragraph", None) or ():
        if paragraph.vertical:
            continue
        runs = []
        for part in paragraph.pdf_paragraph_composition:
            run = part.pdf_line or part.pdf_formula or part.pdf_same_style_characters
            if run:
                runs.append(run)
        chars = [c for run in runs for c in run.pdf_character]
        false = set()
        for i, c in enumerate(chars[1:-1], 1):
            if c.char_unicode != ' ':
                continue
            a, b = chars[i-1], chars[i+1]
            if not (a.box and b.box and a.pdf_style and b.pdf_style and (a.char_unicode or '').isalnum()
                    and (b.char_unicode or '').isalnum()) or a.xobj_id != b.xobj_id:
                continue
            size = max(a.pdf_style.font_size or 0, b.pdf_style.font_size or 0)
            if size and -.1*size < b.box.x-a.box.x2 < .06*size and abs(a.box.y-b.box.y) < .5*size:
                false.add(id(c))
        if not false:
            continue
        parts = []
        for part in paragraph.pdf_paragraph_composition:
            run = part.pdf_line or part.pdf_formula or part.pdf_same_style_characters
            if run and any(id(c) in false for c in run.pdf_character):
                run.pdf_character = [c for c in run.pdf_character if id(c) not in false]
                # 假空格常自成一段，删空后整段不要。
                if not run.pdf_character and not (part.pdf_formula and (run.pdf_curve or run.pdf_form)):
                    continue
            parts.append(part)
        paragraph.pdf_paragraph_composition = parts
        count += len(false)
        paragraph.unicode = _rebuild_paragraph_unicode(paragraph)
    return count


def shift_unit(unit, dy, dx=0):
    """Translate a placed unit without applying its formula offset a second time."""
    if not dy and not dx:
        return unit
    result = copy.copy(unit)
    def moved(box):
        b = copy.copy(box)
        b.x += dx
        b.x2 += dx
        b.y += dy
        b.y2 += dy
        return b
    if unit.unicode:
        result.x += dx
        result.y += dy
    else:
        if unit.formular:
            result.formular = copy.deepcopy(unit.formular)
            result.formular.box = moved(result.formular.box)
            chars = result.formular.pdf_character
            for drawing in [*result.formular.pdf_curve, *result.formular.pdf_form]:
                if drawing.box:
                    drawing.box = moved(drawing.box)
                matrix = list(drawing.relocation_transform or [1, 0, 0, 1, 0, 0])
                matrix[4] += dx
                matrix[5] += dy
                drawing.relocation_transform = matrix
        else:
            result.char = copy.deepcopy(unit.char)
            chars = [result.char]
        for char in chars:
            char.box = moved(char.box)
            if char.visual_bbox and char.visual_bbox.box:
                char.visual_bbox.box = moved(char.visual_bbox.box)
    result.box_cache = result.height_cache = result.width_cache = None
    result._lf_line_y = getattr(unit, "_lf_line_y", unit.box.y) + dy
    return result


def space_formula_lines(units, box, size, gap=None):
    """Keep actual formula extents inside the frame and clear adjacent lines."""
    lines = {}
    gap = max(.7, size*.12) if gap is None else gap
    for unit in units:
        lines.setdefault(round(getattr(unit, "_lf_line_y", unit.box.y), 3), []).append(unit)
    result, ceiling = [], box.y2
    for baseline in sorted(lines, reverse=True):
        line = lines[baseline]
        ink = [u.box for u in line if not u.is_space]
        if not ink:
            result.extend(line)
            continue
        top, bottom = max(b.y2 for b in ink), min(b.y for b in ink)
        dy = min(0, ceiling-top)
        result.extend(shift_unit(u, dy) for u in line)
        ceiling = bottom+dy-gap
    return result, all(u.box.y >= box.y-.25 for u in result if not u.is_space)
