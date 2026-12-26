"""Recover entries in a merged contents paragraph from native word positions."""
from copy import copy
from itertools import groupby
import re

MARK = re.compile(r'(?:[IVXLCDM]+\.|[A-Z]\.|\d{1,2}\.|\d{1,2}(?:\.\d{1,2})+\.?)')


def _compact(text):
    return ''.join(c for c in text.casefold() if c.isalnum())


def _vertical_overlap_ratio(y0, y1, r0, r1):
    shorter = min(y1 - y0, r1 - r0)
    if shorter <= 0:
        return 0.0
    return max(0.0, min(y1, r1) - max(y0, r0)) / shorter


def _group_rows(words, box):
    """Group words into visual rows using >=50% vertical overlap (normalized by shorter box)."""
    rows = []
    for text, rect in sorted(words, key=lambda w: (-(w[1][1] + w[1][3]), w[1][0])):
        x, y, r, t = rect
        mid = (y + t) / 2
        if x < box.x - 1 or r > box.x2 + 1:
            continue
        if not (box.y - 2.5 <= mid <= box.y2 + 2.5 or _vertical_overlap_ratio(y, t, box.y, box.y2) >= 0.30):
            continue
        placed = False
        for row in rows:
            ry0, ry1 = row[0]
            if _vertical_overlap_ratio(y, t, ry0, ry1) >= 0.5 or abs((ry0 + ry1) / 2 - mid) <= 2.0:
                row[0] = (min(ry0, y), max(ry1, t))
                row[1].append((x, text, rect))
                placed = True
                break
        if not placed:
            rows.append([(y, t), [(x, text, rect)]])
    rows.sort(key=lambda row: -(row[0][0] + row[0][1]))
    return [((ry0 + ry1) / 2, sorted(items, key=lambda w: w[0])) for (ry0, ry1), items in rows]


def entries(words, box, page_numbers):
    rows = _group_rows(words, box)
    if not rows:
        return []
    result, current, numbers, edges, starters = [], [], [], [], 0
    for mid, row in rows:
        tokens = [w[1] for w in row]
        # Never merge a new numbered heading into an unfinished entry.
        if current and MARK.fullmatch(tokens[0]):
            current = []
        if not current:
            starters += bool(MARK.fullmatch(tokens[0]))
        current.append((mid, row))
        if len(tokens) > 1 and re.fullmatch(r'[1-9]\d{0,4}', tokens[-1]):
            number = int(tokens[-1])
            if number in page_numbers:
                numbers.append(number)
                edges.append(row[-1][2][2])
                result.append(current)
                current = []
    if len(result) < 3 or starters < max(2, len(result) // 2) or len(set(numbers)) < 2:
        return []
    # Filter to the longest monotonic right-aligned prefix/subset if trailing noise exists.
    if numbers != sorted(numbers):
        return []
    if max(edges) - min(edges) > 4.0:
        return []
    # Geometry alone cannot distinguish a numbered list of rising measurements.
    # Corroborate titles on their actual destination pages before changing the IL.
    matches = 0
    for group, number in zip(result, numbers):
        tokens = [token for _, row in group for _, token, _ in row][:-1]
        if tokens and MARK.fullmatch(tokens[0]):
            tokens = tokens[1:]
        title = _compact(' '.join(tokens))
        if len(title) >= 4 and title in page_numbers[number]:
            matches += 1
    return result if matches >= max(2, (len(result) + 1) // 2) else []


def printed_page_numbers(document):
    # Corroborate printed pagination at distant page margins. A year in a
    # running masthead does not advance with the reader page number.
    # Probe multiple pages because LaTeX preprints often suppress page 1's folio.
    from collections import Counter
    n_pages = len(document)
    probe_indices = sorted({i for i in (0, 1, 2, n_pages - 2, n_pages - 1) if 0 <= i < n_pages})
    offset_votes = Counter()
    for i in probe_indices:
        page = document[i]; h = page.rect.height
        page_offsets = {int(w[4]) - i for w in page.get_text('words') if
                        re.fullmatch(r'[1-9]\d{0,4}', w[4]) and (w[3] < h * .08 or w[1] > h * .92)}
        for first in page_offsets:
            offset_votes[first] += 1
    indices = {int(label): i for i in range(n_pages) if (label := document[i].get_label()).isdigit()}
    min_votes = 2 if len(probe_indices) >= 2 else 1
    best_votes = offset_votes.most_common(1)[0][1] if offset_votes else 0
    if best_votes >= min_votes:
        for first, votes in offset_votes.most_common():
            if votes < best_votes:
                break
            for i in range(n_pages):
                if first + i >= 1:
                    indices.setdefault(first + i, i)
    return {n: _compact(document[i].get_text()) for n, i in indices.items()}


def split_contents(page, words, page_numbers):
    from babeldoc.format.pdf.document_il import Box
    from linguafloat.document_geometry import compose_spacing_diacritics, union
    from linguafloat.document_scientific import composition_chars
    rebuilt, changes = [], []
    toc_entries = []
    toc_ids = set()
    page_box = getattr(getattr(page, 'cropbox', None) or getattr(page, 'mediabox', None), 'box', None)
    page_w = (page_box.x2 - page_box.x) if page_box else 0.0
    for paragraph in page.pdf_paragraph:
        if not paragraph.box or paragraph.vertical:
            rebuilt.append(paragraph); continue
        groups = entries(words, paragraph.box, page_numbers)
        detached_numbers = False
        if not groups and page_w > 0:
            # Handle TOC layouts where BabelDOC placed right-aligned page numbers
            # in an adjacent box to the right of the titles within the same column
            # (extend to col_limit so short-titled sections like "1. Intrinsic mechanism" reach the page numbers).
            col_limit = page_w * 0.52 if paragraph.box.x2 <= page_w * 0.52 else page_w
            extended_x2 = col_limit
            if extended_x2 > paragraph.box.x2 + 2.0:
                ext_box = Box(x=paragraph.box.x, y=paragraph.box.y, x2=extended_x2, y2=paragraph.box.y2)
                groups = entries(words, ext_box, page_numbers)
                detached_numbers = bool(groups)
        if not groups:
            rebuilt.append(paragraph); continue
        frames = []
        for group in groups:
            if detached_numbers:
                in_box = [w for _, row in group for w in row if w[2][2] <= paragraph.box.x2 + 2.0]
                if not in_box:
                    frames = []
                    break
                frames.append(union([Box(*w[2]) for w in in_box]))
            else:
                frames.append(union([Box(*w[2]) for _, row in group for w in row]))
        if len(frames) != len(groups):
            rebuilt.append(paragraph); continue
        buckets = [[] for _ in groups]; valid = True
        for part in paragraph.pdf_paragraph_composition:
            chars = composition_chars(part)
            if not chars or any(not c.box for c in chars): valid=False; break
            tags=[]
            for c in chars:
                mid=(c.box.y+c.box.y2)/2
                hit=[i for i,f in enumerate(frames) if f.y-1<=mid<=f.y2+1]
                if len(hit) == 1:
                    tags.append(hit[0])
                else:
                    # Assign boundary glyphs to the nearest entry within half a line height.
                    nearest = min(range(len(frames)), key=lambda i: min(abs(mid - frames[i].y), abs(mid - frames[i].y2)))
                    gap = max(0.0, frames[nearest].y - mid, mid - frames[nearest].y2)
                    line_h = max(6.0, c.box.y2 - c.box.y)
                    if gap <= line_h * 0.6:
                        tags.append(nearest)
                    else:
                        valid = False
                        break
            if not valid: break
            if len(set(tags))==1:
                buckets[tags[0]].append(part); continue
            field='pdf_line' if part.pdf_line else 'pdf_same_style_characters'
            if not getattr(part,field): valid=False; break
            for i, items in groupby(zip(tags,chars),lambda item:item[0]):
                fragment=copy(part); run=copy(getattr(part,field)); run.pdf_character=[c for _,c in items]
                run.box=union([c.box for c in run.pdf_character]); setattr(fragment,field,run); buckets[i].append(fragment)
        if not valid or not all(buckets):
            rebuilt.append(paragraph); continue
        for i,(parts,frame) in enumerate(zip(buckets,frames)):
            clone=copy(paragraph);clone.pdf_paragraph_composition=parts;clone.box=frame;clone.first_line_indent=False
            clone.unicode=compose_spacing_diacritics(' '.join(
                w[1] for _, row in groups[i] for w in row
                if not detached_numbers or w[2][2] <= paragraph.box.x2 + 2.0
            ))
            if clone.debug_id is not None: clone.debug_id=f'{clone.debug_id}-toc{i}'
            rebuilt.append(clone)
            toc_ids.add(id(clone))
            toc_entries.append((frame, clone, _compact(clone.unicode)))
        changes.append(dict(kind='native_contents_entries',count=len(groups)))
    if toc_entries:
        # Remove stray sibling paragraphs (e.g. a detached leading item number like "4")
        # whose geometry and text were already absorbed into a rebuilt TOC entry, so the
        # original native glyph is not rendered on top of the translated entry.
        cleaned = []
        for other in rebuilt:
            if id(other) in toc_ids or not other.box:
                cleaned.append(other)
                continue
            has_graphics = any(
                part.pdf_formula and (part.pdf_formula.pdf_curve or part.pdf_formula.pdf_form)
                for part in getattr(other, 'pdf_paragraph_composition', ())
            )
            other_key = _compact(other.unicode or '')
            absorbed = False
            if other_key and not has_graphics:
                ob = other.box
                oarea = max(0.0, (ob.x2 - ob.x) * (ob.y2 - ob.y))
                ocx, ocy = (ob.x + ob.x2) / 2, (ob.y + ob.y2) / 2
                for frame, entry, entry_key in toc_entries:
                    if getattr(other, 'xobj_id', None) != getattr(entry, 'xobj_id', None):
                        continue
                    if len(other_key) >= len(entry_key) or other_key not in entry_key:
                        continue
                    # Expand frame slightly for PDF vs PyMuPDF glyph ascent differences.
                    fx0, fy0, fx1, fy1 = frame.x - 2.5, frame.y - 2.5, frame.x2 + 2.5, frame.y2 + 2.5
                    inter = max(0.0, min(ob.x2, fx1) - max(ob.x, fx0)) * max(0.0, min(ob.y2, fy1) - max(ob.y, fy0))
                    center_inside = fx0 <= ocx <= fx1 and fy0 <= ocy <= fy1
                    if center_inside and (oarea <= 0.0 or inter / oarea >= 0.75):
                        absorbed = True
                        changes.append(dict(kind='contents_absorbed_duplicate', text=(other.unicode or '').strip()[:40]))
                        break
            if not absorbed:
                cleaned.append(other)
        rebuilt = cleaned
        if getattr(page, 'pdf_character', None):
            kept_chars = []
            for ch in page.pdf_character:
                cb = getattr(ch, 'box', None)
                ckey = _compact(getattr(ch, 'char_unicode', None) or '')
                if cb and ckey:
                    ccx, ccy = (cb.x + cb.x2) / 2, (cb.y + cb.y2) / 2
                    if any(
                        getattr(ch, 'xobj_id', None) == getattr(entry, 'xobj_id', None)
                        and frame.x - 1.5 <= ccx <= frame.x2 + 1.5
                        and frame.y - 1.5 <= ccy <= frame.y2 + 1.5
                        and ckey in entry_key
                        for frame, entry, entry_key in toc_entries
                    ):
                        continue
                kept_chars.append(ch)
            page.pdf_character[:] = kept_chars
    page.pdf_paragraph[:]=rebuilt
    return changes
