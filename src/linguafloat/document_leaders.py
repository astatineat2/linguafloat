"""带引导点的目录、插图目录、表格目录，以及“缩写—全称”两列对照表。

版面识别常把整页条目并成一个段落，译文便连成一片。这里按原稿的行拆开：
编号、引导点、页码、缩写这些不需要翻译的字留在原位，只把标题单独送去翻译；
排版完成后，再按原稿的点距把引导点补到译文末尾。
"""
from __future__ import annotations

from copy import copy
import re

from linguafloat.document_contents import MARK, _group_rows

_PAGE = re.compile(r'[1-9]\d{0,4}|[ivxlc]{1,7}')
_DOTS = re.compile(r'[.·․…]+')
# 缩写栏只认短的单个词，且至少含一个大写字母：2D、CDW、T_N、X-ray 不算句子开头。
_ABBREVIATION = re.compile(r'(?=[^A-Z]*[A-Z])[A-Za-z0-9][A-Za-z0-9.&/+-]{0,11}')


def _leader(tokens):
    """行尾是否为“引导点 + 页码”，返回引导点的点数。"""
    if len(tokens) < 3 or not _PAGE.fullmatch(tokens[-1]):
        return 0
    count = 0
    for token in reversed(tokens[:-1]):
        if not _DOTS.fullmatch(token):
            break
        count += len(token) * (3 if '…' in token else 1)
    return count


def leader_entries(words, box):
    """返回 [(行列表, 右缘)]；每个条目的最后一行以页码结尾。"""
    rows = _group_rows(words, box)
    counts = [_leader([w[1] for w in row]) for _, row in rows]
    solid = [i for i, n in enumerate(counts) if n >= 4]
    if len(solid) < 3:
        return []
    # 双栏目录的一行里会出现两组引导点，这里不猜。
    if any(re.search(r'(?:\.\s*){5,}\d+\s+\S.*(?:\.\s*){5,}', ' '.join(w[1] for w in rows[i][1])) for i in solid):
        return []
    edges = sorted(rows[i][1][-1][2][2] for i in solid)
    edge = edges[len(edges) // 2]
    if sum(abs(e - edge) <= 2 for e in edges) < len(edges) * .8:
        return []
    pitch = min((a[0] - b[0] for a, b in zip(rows, rows[1:]) if a[0] - b[0] > 4), default=0)
    result, start = [], 0
    for i, (mid, row) in enumerate(rows):
        if abs(row[-1][2][2] - edge) > 2 or not re.search(r'(?:\d|\b[ivxlc]+)$', row[-1][1]):
            continue
        first = i
        # 折行标题：上一行没有页码、行距正常，且写到了接近页码的位置。
        while first > start and not MARK.fullmatch(rows[first][1][0][1]):
            above = rows[first - 1]
            left = min(rows[first][1][0][0], above[1][0][0])
            if (above[0] - rows[first][0] > max(pitch * 1.4, 8)
                    or above[1][-1][2][2] < left + (edge - left) * .75):
                break
            first -= 1
        result.append(rows[first:i + 1])
        start = i + 1
    return [(entry, edge) for entry in result]


def glossary_entries(words, box):
    """两列对照表：左列是短缩写，右列左缘对齐；返回 [(行列表, 右列左缘)]。"""
    rows = _group_rows(words, box)
    if len(rows) < 4:
        return []
    pairs = [row for _, row in rows if len(row) > 1 and _ABBREVIATION.fullmatch(row[0][1])]
    if len(pairs) < 4:
        return []
    left = sorted(row[0][0] for row in pairs)[len(pairs) // 2]
    column = sorted(row[1][0] for row in pairs)[len(pairs) // 2]
    gaps = [row[1][0] - row[0][2][2] for row in pairs]
    height = min(row[0][2][3] - row[0][2][1] for row in pairs)
    result = []
    for mid, row in rows:
        if abs(row[0][0] - left) <= 1.5 and len(row) > 1 and abs(row[1][0] - column) <= 1.5 \
                and _ABBREVIATION.fullmatch(row[0][1]):
            result.append([(mid, row)])
        elif result and abs(row[0][0] - column) <= 1.5:
            result[-1].append((mid, row))
        else:
            return []
    # 普通段落碰巧对齐时，词间距不会一行宽一行窄。
    if len(result) < 4 or max(gaps) < height * 1.5 or max(gaps) - min(gaps) < 2:
        return []
    return [(entry, column) for entry in result]


def _split(page, paragraphs, entries, fixed, suffix):
    """按条目重建段落。fixed(条目序号, 是否末行, 字, 该行全部字) 为真的字留在页面原位。"""
    from babeldoc.format.pdf.document_il import Box
    from linguafloat.document_geometry import source_style, union
    from linguafloat.document_scientific import composition_chars
    bands = [(n, k == len(rows) - 1, min(w[2][1] for w in row), max(w[2][3] for w in row))
             for n, (rows, _) in enumerate(entries) for k, (_, row) in enumerate(rows)]

    def band(char):
        middle = (char.box.y + char.box.y2) / 2
        best = min(bands, key=lambda b: abs(middle - (b[2] + b[3]) / 2))
        return best if best[2] - 3 <= middle <= best[3] + 3 else None

    owned, per_row, touched = {}, {}, []
    for paragraph in paragraphs:
        chars = [c for part in paragraph.pdf_paragraph_composition for c in composition_chars(part)]
        if not chars or any(not c.box for c in chars):
            continue
        hits = [(c, band(c)) for c in chars]
        if not any(b for _, b in hits):
            continue
        touched.append(paragraph)
        for c, b in hits:
            if b:
                owned[id(c)] = b
                per_row.setdefault(b, []).append(c)
    for row in per_row.values():
        row.sort(key=lambda c: c.box.x)
    stay = {b: fixed(b[0], b[1], row) for b, row in per_row.items()}
    buckets, template, rebuilt, moved = {}, {}, [], []
    for paragraph in page.pdf_paragraph:
        if not any(paragraph is p for p in touched):
            rebuilt.append(paragraph)
            continue
        rest, order = [], []
        for part in paragraph.pdf_paragraph_composition:
            groups = []
            for c in composition_chars(part):
                b = owned.get(id(c))
                key = None if b is None else 'fixed' if id(c) in stay[b] else b[0]
                if groups and groups[-1][0] == key:
                    groups[-1][1].append(c)
                else:
                    groups.append((key, [c]))
            for key, chars in groups:
                if key == 'fixed':
                    moved.extend(c for c in chars if (c.char_unicode or '').strip())
                    continue
                piece = part
                if len(groups) > 1:
                    name = next(n for n in ('pdf_line', 'pdf_formula', 'pdf_same_style_characters', 'pdf_character')
                                if getattr(part, n, None))
                    run = copy(getattr(part, name))
                    run.pdf_character, run.box = chars, union([c.box for c in chars])
                    piece = copy(part)
                    setattr(piece, name, run)
                if key is None:
                    rest.append(piece)
                    continue
                if key not in buckets:
                    template[key] = paragraph
                    order.append(key)
                buckets.setdefault(key, []).append(piece)
        if rest:
            paragraph.pdf_paragraph_composition = rest
            paragraph.pdf_style = source_style(rest, paragraph.pdf_style)
            paragraph.box = union([c.box for p in rest for c in composition_chars(p)])
            paragraph.unicode = ' '.join(''.join(c.char_unicode or '' for c in composition_chars(p)) for p in rest)
            rebuilt.append(paragraph)
        rebuilt.extend(('entry', key) for key in order)
    ordered = []
    for item in rebuilt:
        if not isinstance(item, tuple):
            ordered.append(item)
            continue
        key = item[1]
        parts, clone = buckets[key], copy(template[key])
        chars = [c for p in parts for c in composition_chars(p)]
        # 同一条目的上标、公式可能来自另一个段落，按原稿位置重新排好。
        lines = {}
        for p in parts:
            head = composition_chars(p)[0]
            lines.setdefault(id(p), (-owned[id(head)][3], head.box.x))
        parts.sort(key=lambda p: lines[id(p)])
        clone.pdf_paragraph_composition = parts
        clone.pdf_style = source_style(parts, clone.pdf_style)
        clone.first_line_indent = False
        clone.layout_label = 'plain text'
        frame = union([c.box for c in chars])
        rows, _ = entries[key]
        limit = max([frame.x2] + [w[2][2] for _, row in rows for w in row if not _PAGE.fullmatch(w[1])])
        numbers = [c.box.x for b, row in per_row.items() if b[0] == key and b[1]
                   for c in row if id(c) in stay[b] and c.box.x > frame.x and (c.char_unicode or '').strip().isalnum()]
        size = getattr(clone.pdf_style, 'font_size', 10) or 10
        if numbers:
            limit = min(limit, min(numbers) - size * .5)
        clone.box = Box(frame.x, frame.y, max(limit, min(frame.x2, limit)), frame.y2)
        clone.unicode = ' '.join(''.join(c.char_unicode or '' for c in composition_chars(p)) for p in parts)
        orders = [c.render_order for c in chars if c.render_order is not None]
        if orders:
            clone.render_order = min(orders)
        clone.debug_id = f'{clone.debug_id}-{suffix(key, per_row, stay)}{key}'
        ordered.append(clone)
    page.pdf_paragraph[:] = ordered
    page.pdf_character.extend(moved)
    return len(buckets)


def _page_frame(page):
    from babeldoc.format.pdf.document_il import Box
    b = page.cropbox.box
    return Box(b.x, b.y, b.x2, b.y2)


def _fixed_leader(entries):
    def fixed(index, last, row):
        rows, _ = entries[index]
        visible = [c for c in row if (c.char_unicode or '').strip()]
        stay = set()
        if last and visible:
            tail = visible[-1]
            for c, after in zip(reversed(visible), [None, *reversed(visible)]):
                if (not re.fullmatch(r'[0-9ivxlc]', c.char_unicode or '') or abs(c.box.y - tail.box.y) > .5
                        or c.pdf_style.font_id != tail.pdf_style.font_id
                        or abs(c.pdf_style.font_size - tail.pdf_style.font_size) > .1
                        or (after is not None and after.box.x - c.box.x2 > 1)):
                    break
                stay.add(id(c))
            left = [c for c in visible if id(c) not in stay]
            # 引导点之间有间隔；标题末尾紧贴文字的句点不算。
            while left and left[-1].char_unicode in '.·․…':
                if len(left) > 1 and left[-2].char_unicode not in '.·․…' and left[-1].box.x - left[-2].box.x2 < .8:
                    break
                stay.add(id(left.pop()))
        # 编号只在条目首行；与标题之间留有明显空档才算编号。
        first = rows[0][1]
        if visible and (len(rows) == 1 or not last) and len(first) > 1 and re.fullmatch(MARK.pattern + r'|\d{1,2}', first[0][1]) \
                and first[1][0] - first[0][2][2] > 4 and abs(
                    (first[0][2][1] + first[0][2][3]) / 2 - (visible[0].box.y + visible[0].box.y2) / 2) < 4:
            cut = (first[0][2][2] + first[1][0]) / 2
            stay |= {id(c) for c in visible if (c.box.x + c.box.x2) / 2 < cut}
        title = [c for c in visible if id(c) not in stay]
        if title and stay:
            # 标题两侧的空格不带进标题，否则标题会左移，贴到编号上。
            stay |= {id(c) for c in row if not (c.char_unicode or '').strip()
                     and (c.box.x < title[0].box.x or c.box.x >= title[-1].box.x)}
        return stay
    return fixed


def split_leader_rows(page, words):
    if not page.cropbox or not words:
        return []
    box = _page_frame(page)
    entries = leader_entries(words, box)
    if entries:
        def suffix(key, per_row, stay):
            # 原稿标题写满整行、没有地方放引导点时，译文变短后仍应补上。
            rows = entries[key][0]
            tokens = [w[1] for w in rows[-1][1]]
            full = _leader(tokens) or (MARK.fullmatch(rows[0][1][0][1]) and '.' in rows[0][1][0][1])
            return 'tocdots' if full else 'toc'
        count = _split(page, [p for p in page.pdf_paragraph if p.box and not p.vertical], entries,
                       _fixed_leader(entries), suffix)
        return [dict(kind='native_leader_entries', count=count)] if count else []
    changes = []
    for paragraph in list(page.pdf_paragraph):
        if not paragraph.box or paragraph.vertical:
            continue
        pairs = glossary_entries(words, paragraph.box)
        if not pairs:
            continue

        def fixed(index, last, row, pairs=pairs):
            return {id(c) for c in row if (c.box.x + c.box.x2) / 2 < pairs[index][1] - 1}
        count = _split(page, [paragraph], pairs, fixed, lambda *_: 'toc')
        changes.append(dict(kind='native_glossary_rows', count=count))
    return changes


def take_leaders(page):
    """排版前取走引导点，避免它们挡住比原文长的译文。"""
    if not any('-tocdots' in str(p.debug_id or '') for p in page.pdf_paragraph):
        return []
    dots = [c for c in page.pdf_character if (c.char_unicode or '') in ('.', '·', '․', '…') and c.box]
    rows = {}
    for c in dots:
        rows.setdefault((round(c.box.y), c.pdf_style.font_id), []).append(c)
    leaders = [c for row in rows.values() if len(row) >= 4 for c in row]
    if not leaders:
        return []
    ys = [(p.box.y - 3, p.box.y2 + 3) for p in page.pdf_paragraph if '-tocdots' in str(p.debug_id or '') and p.box]
    leaders += [c for row in rows.values() if len(row) < 4 for c in row if any(a <= c.box.y <= b for a, b in ys)]
    # 编号 1.1 里的点不是引导点：它左右紧贴数字。
    others = [c for c in page.pdf_character if c.box and (c.char_unicode or '').isalnum()]
    leaders = [c for c in leaders if not any(abs(o.box.y - c.box.y) < 1 and (
        abs(o.box.x2 - c.box.x) < .8 and any(abs(q.box.y - c.box.y) < 1 and abs(q.box.x - c.box.x2) < .8 for q in others))
        for o in others)]
    ids = {id(c) for c in leaders}
    page.pdf_character[:] = [c for c in page.pdf_character if id(c) not in ids]
    return leaders


def _move(chars, dy, dx=0):
    for c in chars:
        c.box = copy(c.box)
        c.box.y, c.box.y2 = c.box.y + dy, c.box.y2 + dy
        c.box.x, c.box.x2 = c.box.x + dx, c.box.x2 + dx
        if c.visual_bbox and c.visual_bbox.box:
            c.visual_bbox = copy(c.visual_bbox)
            v = c.visual_bbox.box = copy(c.visual_bbox.box)
            v.y, v.y2 = v.y + dy, v.y2 + dy
            v.x, v.x2 = v.x + dx, v.x2 + dx


def refill_leaders(page, leaders, original_box):
    """按原稿的点距从译文末尾补点到页码；页码与译文末行、编号与译文首行对齐。"""
    if not leaders:
        return 0
    from linguafloat.document_scientific import composition_chars
    rows = {}
    for c in leaders:
        rows.setdefault(round(c.box.y), []).append(c.box.x)
    steps = sorted(b - a for r in rows.values() for a, b in zip(sorted(r), sorted(r)[1:]) if b - a > .5)
    pitch = steps[len(steps) // 2] if steps else 0
    if not pitch:
        page.pdf_character.extend(leaders)
        return 0
    sample, count, used = leaders[0], 0, set()
    width, height = sample.box.x2 - sample.box.x, sample.box.y2 - sample.box.y
    native = [c for c in page.pdf_character if c.box and (c.char_unicode or '').strip()]
    for paragraph in page.pdf_paragraph:
        name = str(paragraph.debug_id or '')
        frame = original_box(paragraph) if '-toc' in name else None
        if not frame:
            continue
        near = [c for c in leaders if frame.y - 4 <= c.box.y <= frame.y2 and id(c) not in used]
        used.update(map(id, near))
        glyphs = [c for part in paragraph.pdf_paragraph_composition for c in composition_chars(part)
                  if c.box and (c.char_unicode or '').strip()]
        beside = [c for c in native if frame.y - 4 <= c.box.y <= frame.y2 - 2]
        number = [c for c in beside if c.box.x >= frame.x2 - 1 and re.fullmatch(r'[0-9ivxlc]', c.char_unicode or '')]
        if number:
            low = min(c.box.y for c in number)
            number = [c for c in number if c.box.y - low < 1]
        if not glyphs or not number:
            page.pdf_character.extend(near)
            continue
        size = max(c.pdf_style.font_size for c in glyphs)
        # 字框下缘就是基线；只看正文大小的字，不受上下标影响。
        plain = [c for c in glyphs if c.pdf_style.font_size > size * .85]
        mark = [c for c in beside if c.box.x2 < frame.x]
        head = max(c.box.y for c in mark) if mark else low if frame.y2 - frame.y < size * 1.6 else None
        first = _baseline(plain, True, size)
        if head is not None and .05 < abs(head - first) < size * .35:
            _move([c for part in paragraph.pdf_paragraph_composition for c in composition_chars(part) if c.box], head - first)
        base = _baseline(plain, False, size)
        if abs(base - low) > .05:
            _move(number, base - low)
        if '-tocdots' not in name:
            continue
        end = max(c.box.x2 for c in glyphs if c.box.y < base + size * .7)
        top = min(c.box.x for c in number)
        phase = near[0].box.x if near else sample.box.x
        x = phase - (int((phase - end) // pitch) + 1) * pitch
        while x < end + pitch * .5:
            x += pitch
        while x + width < top - pitch * .3:
            dot = copy(sample)
            dot.box = copy(sample.box)
            dot.box.x, dot.box.x2, dot.box.y, dot.box.y2 = x, x + width, base, base + height
            dot.visual_bbox = None
            page.pdf_character.append(dot)
            count += 1
            x += pitch
    page.pdf_character.extend(c for c in leaders if id(c) not in used)
    return count


def align_contents_numbers(page, words, original_box):
    """没有引导点的目录：译文写完后，页码移回原稿的页码栏，并与译文末行对齐。"""
    from linguafloat.document_scientific import composition_chars
    if not any(re.search(r'-toc\d', str(p.debug_id or '')) for p in page.pdf_paragraph):
        return 0
    numbers = [(text, rect) for text, rect in words if _PAGE.fullmatch(text) and text.isdigit()]
    numbers = [w for w in numbers if sum(abs(w[1][2] - q[1][2]) <= 2 for q in numbers) >= 3]
    count = 0
    for paragraph in list(page.pdf_paragraph):
        name, frame = str(paragraph.debug_id or ''), original_box(paragraph)
        if '-tocdots' in name or not frame or not ('-toc' in name or MARK.match(paragraph.unicode or '')):
            continue
        glyphs = [c for part in paragraph.pdf_paragraph_composition for c in composition_chars(part)
                  if c.box and (c.char_unicode or '').strip()]
        inside = [w for w in numbers if frame.y - 2 <= (w[1][1] + w[1][3]) / 2 <= frame.y2 + 2]
        own = [w for w in inside if abs(w[1][2] - frame.x2) <= 2.5]
        beside = sorted((w for w in inside if w[1][0] >= frame.x2 - 1), key=lambda w: (w[1][0], w[1][1]))
        if not glyphs or not (own or beside):
            continue
        text, rect = min(own, key=lambda w: w[1][1]) if own else beside[0]
        size = max(c.pdf_style.font_size for c in glyphs)
        if own:
            tail = glyphs[-len(text):]
            shift = rect[2] - tail[-1].box.x2
            if (''.join(c.char_unicode for c in tail) != text or len(glyphs) == len(tail) or shift < .5
                    or max(c.box.y for c in tail) - min(c.box.y for c in tail) > 1):
                continue
            _move(tail, 0, shift)
            count += 1
            continue
        # 页码是另外的字：译文行数比原文少时会落空，移到译文末行的基线上。
        others = [c for c in page.pdf_character if c.box]
        others += [c for q in page.pdf_paragraph if q is not paragraph
                   for part in q.pdf_paragraph_composition for c in composition_chars(part) if c.box]
        digits = [c for c in others if (c.char_unicode or '').isdigit() and rect[0] - 1 <= c.box.x and c.box.x2 <= rect[2] + 1
                  and rect[1] - 1 <= (c.box.y + c.box.y2) / 2 <= rect[3] + 1]
        if sorted(c.char_unicode for c in digits) != sorted(text):
            continue
        plain = [c for c in glyphs if c.pdf_style.font_size > size * .85]
        rise = _baseline(plain, False, size) - min(c.box.y for c in digits)
        if abs(rise) > .05 and -size * .35 < rise < frame.y2 - frame.y:
            _move(digits, rise)
            count += 1
    return count


def _baseline(chars, top, size):
    """首行或末行的基线：取该行里出现最多的下缘。"""
    edge = max(c.box.y for c in chars) if top else min(c.box.y for c in chars)
    line = [round(c.box.y, 2) for c in chars if abs(c.box.y - edge) < size * .6]
    return max(sorted(set(line)), key=line.count)
