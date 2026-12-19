"""Native glyph and stroke evidence for scientific fields in inspectable PDFs."""
from __future__ import annotations

import re
from statistics import median


_FIELD = r'[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)*'
_CODE = re.compile(rf'(?:{_FIELD}\({_FIELD}\)|{_FIELD})(?![\w(])', re.ASCII)
_BULLET = re.compile(r'^[\u2022\u25cf\u25aa]\s+')
_UNIT = re.compile(r'(?:[pnumkMGT\u00b5\u03bc]?(?:Pa|Hz|eV|[mAsVWTJNgF])|deg|rad|min|h|kg|K|mol|\u03a9)'
                   r'(?:[23\u00b2\u00b3])?(?:[/*\u00b7](?:s|m|kg|mol)(?:[23\u00b2\u00b3])?)*')


def _native_lines(page):
    import pymupdf as f
    from linguafloat.document_graphics import label_text

    if page.rotation:
        return
    strokes = None
    hidden = [f.Rect(s['bbox']) for s in page.get_texttrace()
              if s.get('type') == 3 or s.get('opacity', 1) <= .05]
    for block in page.get_text('rawdict', flags=f.TEXTFLAGS_RAWDICT & ~f.TEXT_PRESERVE_IMAGES)['blocks']:
        for line in block.get('lines', []):
            if line.get('dir') != (1., 0.):
                continue
            chars = [dict(char, size=span['size']) for span in line['spans'] for char in span['chars']]
            for i in range(1, len(chars)-1):
                before, char, after = chars[i-1:i+2]
                if not char['c'].isspace():
                    continue
                neighbors = label_text(before['c']) + label_text(after['c'])
                if not neighbors.isascii() or not neighbors.isalnum():
                    continue
                left, right = before['bbox'][2], after['bbox'][0]
                size, baseline = char['size'], char['origin'][1]
                if not size*.14 <= right-left <= size*.65:
                    continue
                if strokes is None:
                    strokes = [
                        (item[1], item[2])
                        for drawing in page.get_cdrawings()
                        if drawing.get('type') in {'s', 'fs'}
                        for item in drawing['items']
                        if item[0] == 'l'
                        and abs(item[1][1] - item[2][1]) <= .15
                        and .6 <= abs(item[1][0] - item[2][0]) <= 9
                    ]
                for a, b in strokes:
                    x0, x1 = (a[0], b[0]) if a[0] <= b[0] else (b[0], a[0])
                    if (abs(a[1]-baseline) <= size*.12 and left-.4 <= x0 < x1 <= right+.4
                            and x1-x0 >= (right-left)*.6):
                        chars[i] = dict(char, c='_')
                        break
            content, boxes, original = '', [], ''
            for char in chars:
                text = label_text(char['c'])
                content += text
                boxes.extend([char['bbox']]*len(text))
            for span in line['spans']:
                original += ''.join(c['c'] for c in span['chars'])
            bounds = f.Rect(line['bbox'])
            if content.strip() and not any(rect.contains((bounds.tl+bounds.br)/2) for rect in hidden):
                yield content, boxes, original


def _box(boxes):
    return [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]


def document_field_names(document):
    """Corroborate ambiguous list items with native data columns or bindings."""
    from linguafloat.document_graphic_layout import native_grid_cells, native_table_regions

    names = set()
    for page in document:
        for area in native_table_regions(page):
            for field in table_field_cells(page, native_grid_cells(page, area)):
                name = field.get('field_name')
                if name:
                    names.add(name)
        # A lone word in prose is not evidence. A variable assigned an
        # expression involving coded field names is independently identifiable.
        for text, _, _ in _native_lines(page):
            for match in re.finditer(rf'\b({_FIELD})\s*=\s*({_FIELD})(?![\w])', text):
                if '_' in match[2]:
                    names.add(match[1])
    return names


def bullet_entries(page, *, field_names=()):
    """Keep native single-line bullet anchors separate from page-wide text blocks."""
    rows = []
    for text, boxes, original in _native_lines(page):
        bullet = _BULLET.match(text)
        if not bullet:
            continue
        box = _box(boxes[:len(text.rstrip())])
        match = _CODE.match(text, bullet.end())
        row = dict(box=box, text=text.rstrip(), size=box[3]-box[1])
        if match and ('_' in match[0] or match[0] in field_names
                      or '(' in match[0] and match[0].split('(', 1)[1][:-1] in field_names):
            if not text[match.end():].strip():
                row['preserve_box'] = box
                row['copy_text'] = text.rstrip()
                if '_' not in match[0]:
                    row['_needs_list_context'] = True
            elif re.match(r'\s*[:\u2013\u2014]\s*\S', text[match.end():]):
                # A separated field label is immutable; its description is not.
                row['preserve_box'] = _box(boxes[:match.end()])
                row['copy_text'] = text[:match.end()]
        row['literal'] = original.rstrip()
        rows.append(row)
    columns = []
    for row in sorted(rows, key=lambda r:r['box'][0]):
        if columns and abs(row['box'][0]-columns[-1][0]['box'][0]) <= 3:
            columns[-1].append(row)
        else:
            columns.append([row])
    result = []
    for column in columns:
        column.sort(key=lambda r:r['box'][1])
        code_rows = [r for r in column if r.get('preserve_box') == r['box']
                     and not r.get('_needs_list_context')]
        for row in column:
            if row.pop('_needs_list_context', False) and sum(
                    abs(r['box'][1]-row['box'][1]) <= 5*row['size'] for r in code_rows) < 2:
                row.pop('preserve_box', None)
                row.pop('copy_text', None)
        result.extend(column)
    return result


def list_envelopes(page, entries):
    """Reserve an entire proven field list, including otherwise editable gutters."""
    import pymupdf as f
    if not entries:
        return []
    native = [f.Rect(l['bbox']) for b in page.get_text('dict', flags=f.TEXTFLAGS_DICT & ~f.TEXT_PRESERVE_IMAGES)['blocks']
              for l in b.get('lines', []) if any(s['text'].strip() for s in l['spans'])]
    height = median(r['size'] for r in entries)
    groups = []
    for row in sorted(entries, key=lambda r:r['box'][1]):
        if groups and row['box'][1] - groups[-1][-1]['box'][1] <= height*2.5:
            groups[-1].append(row)
        else:
            groups.append([row])
    result = []
    for group in groups:
        if len(group) < 3 or any(r.get('preserve_box') != r['box'] for r in group):
            continue
        box = (f.Rect(_box([r['box'] for r in group])) + (-2, -2, 2, 2)) & page.rect
        owned = [f.Rect(r['box']) + (-.3, -.3, .3, .3) for r in group]
        if all(any(r.contains(line) for r in owned) for line in native if line.intersects(box)):
            result.append(dict(box=list(box)))
    return result


def table_field_cells(page, cells):
    """Return proven fields/units without assuming every first column is data."""
    import pymupdf as f
    by_column = {}
    for cell in cells:
        by_column.setdefault((cell['grid'], cell['column']), []).append(cell)
    fields = []
    native = [(text.strip(), f.Rect(_box(boxes)), original.strip()) for text, boxes, original in _native_lines(page)]
    for column in by_column.values():
        rows = []
        for cell in column:
            rect = f.Rect(cell['box'])
            members = [(text, list(box), original) for text, box, original in native
                       if rect.contains((box.tl+box.br)/2)]
            if len(members) == 1:
                rows.append((cell, *members[0]))
        typed = sum(bool(_UNIT.fullmatch(t.replace(' ', ''))) for _, t, _, _ in rows)
        coded = sum(bool('_' in t and _CODE.fullmatch(t)) for _, t, _, _ in rows)
        for cell, text, box, original in rows:
            code = _CODE.fullmatch(text)
            if code and ('_' in text or coded >= max(2, len(column)*.5) and re.fullmatch(r'[a-z][A-Za-z0-9]*', text)):
                fields.append(dict(box=box, field_name=text,
                                   copy_text=text if '_' in text and original != text else None))
            elif typed >= max(2, len(column)*.65) and _UNIT.fullmatch(text.replace(' ', '')):
                fields.append(dict(box=cell['box']))
    return fields


def restore_field_copy(source, target, fields):
    """Keep the original vector ink and give only confirmed identifiers copy text."""
    import pymupdf as f
    from linguafloat.document_clip import show_source_region

    patches = []
    for field in fields:
        if not field.get('copy_text'):
            continue
        box = (f.Rect(field['box']) + (-.15, -.15, .15, .15)) & source.rect
        text = source.get_textbox(box).split()
        if text and target.get_textbox(box).split() == text:
            patches.append((box, field['copy_text']))
    for box, _ in patches:
        target.add_redact_annot(box, fill=False, cross_out=False)
    if patches:
        target.apply_redactions(images=0, graphics=0, text=0)
    for box, text in patches:
        target.draw_rect(box, color=None, fill=(1, 1, 1), overlay=True)
        show_source_region(target, box, source.parent, source.number, actual_text=text)
