"""Source-grounded bibliography boundaries and original mathematical glyphs."""
from __future__ import annotations

import copy
import hashlib
import json
import re
import unicodedata
from linguafloat.document_quantities import STYLE, STYLE_TAG, assess as assess_quantities, numbers as prose_numbers
from concurrent.futures import ThreadPoolExecutor


_OVER_MARKS = 'ˆ~˜¯ˉ'


def normalize_formula_baseline(formula, size):
    """Anchor inline formulas to their own full-size glyphs, not another line."""
    if getattr(formula, "_lf_caption_marker", False):
        return
    if not formula.box or not size or formula.box.y2 - formula.box.y > size * 1.6:
        return
    full = [c for c in formula.pdf_character
            if c.box and c.pdf_style and (c.char_unicode or "").strip() and c.char_unicode != "ˆ"
            and c.pdf_style.font_size and .85 * size <= c.pdf_style.font_size <= 1.15 * size]
    # ˆ、波浪号、Å 的圆圈画得比字母高或低，不能拿来当基线。
    bases = [c.box.y for c in full if c.char_unicode not in _OVER_MARKS+"˚"] or [c.box.y for c in full]
    if not bases:
        return  # Standalone superscripts/subscripts keep their intentional shift.
    clusters = {}
    for y in bases:
        clusters.setdefault(round(y, 1), []).append(y)
    group = max(clusters.values(), key=len)
    if max(bases) - min(bases) > size * .4:
        return  # Fractions and stacked equations are not inline baselines.
    formula.y_offset = formula.box.y - sum(group) / len(group)


def reference_title(text):
    """Only translate a title when both metadata boundaries are explicit."""
    quoted = re.search(r'[“"]([^”"]{12,})[”"]', text)
    if quoted:
        return text[:quoted.start(1)], quoted[1], text[quoted.end(1):]
    authors = re.match(r"^(.+?(?:et al\.|[A-Z]\.))\s+([A-Z](?:[a-z]|\s).*)$", text)
    if not authors:
        return None
    journal = re.search(r"\s+(?:Nature\b|Nat\.|N\.\s+J\.|SciPost\s+Phys\.|ACS\s+Nano\b|Nano\s+Lett\.|Adv\.|Phys\.|Sci\.|IEEE\b|J\.|Appl\.|Rev\.|Commun\.)", authors[2])
    if not journal or not re.search(r"\b(?:19|20)\d{2}\b", authors[2][journal.start():]):
        return None
    start = authors.start(2)
    end = start + journal.start()
    return text[:start], text[start:end], text[end:]


def reference_entries(page, in_references=False):
    import pymupdf as fitz
    from linguafloat.document_references import _bibliographic_entry, _digital_lines, _reference_column_split, is_heading

    words = page.get_text("words")
    vocabulary = {unicodedata.normalize("NFKC", w[4]).strip(".,;:()[]\"'").casefold() for w in words}
    lines = _digital_lines(page)
    headings = [r["box"] for r in lines if r["horizontal"] and is_heading(r["text"])]
    if not headings and not in_references:
        return []
    anchors = [w for w in words if re.fullmatch(r"\[\d{1,3}\]|\d{1,3}\.", w[4]) and w[7] == 0]
    if headings:
        split = _reference_column_split(lines, page)

        def order(box, *, bottom=False):
            return (split is not None and box[0] >= split, box[3 if bottom else 1])

        start = min(order(box, bottom=True) for box in headings)
        anchors = [w for w in anchors if order(w) >= start]
    columns = []
    for word in sorted(anchors, key=lambda w: (w[0], w[1])):
        # Publishers align either edge of the marker column. A second digit
        # moves the left edge but must not start an overlapping new column.
        col = next((c for c in columns if abs(c[0][0] - word[0]) < 4
                    or abs(c[0][2] - word[2]) < 4), None)
        if col is None:
            columns.append([word])
        else:
            col.append(word)
    entries = []
    for column in sorted(columns, key=lambda c: min(w[0] for w in c)):
        column.sort(key=lambda w: w[1])
        x0 = column[0][0]
        x1 = min((c[0][0] - 8 for c in columns if c[0][0] > x0 + 80), default=page.rect.width - 18)
        for i, anchor in enumerate(column):
            top = anchor[1] - 1
            bottom = column[i + 1][1] - 1 if i + 1 < len(column) else page.rect.height - 25
            rows = {}
            for word in words:
                if word is anchor or not (anchor[2] + 1 < word[0] < x1 and top <= (word[1]+word[3])/2 < bottom):
                    continue
                rows.setdefault((word[5], word[6]), []).append(word)
            ordered = sorted(rows.values(), key=lambda row: min(w[1] for w in row))
            chosen = []
            last_bottom = anchor[3]
            for row in ordered:
                if min(w[1] for w in row) - last_bottom > (anchor[3]-anchor[1]) * 1.5:
                    break
                chosen.extend(sorted(row, key=lambda w: w[0]))
                last_bottom = max(w[3] for w in row)
            if not chosen:
                continue
            box = fitz.Rect(chosen[0][:4])
            for word in chosen[1:]:
                box |= fitz.Rect(word[:4])
            tokens = []
            for word in chosen:
                token = unicodedata.normalize("NFKC", word[4])
                if tokens and tokens[-1][0].endswith("-") and tokens[-1][1] != (word[5], word[6]):
                    before, row = tokens.pop()
                    combined = before[:-1] + token
                    # Remove a line-wrap hyphen only with another intact occurrence.
                    token = combined if combined.strip(".,;:()[]\"'").casefold() in vocabulary else before + token
                tokens.append((token, (word[5], word[6])))
            text = " ".join(token for token, _ in tokens)
            if _bibliographic_entry(text):
                entries.append(dict(number=anchor[4], marker=list(anchor[:4]), box=list(box), text=text))
    return entries


def composition_chars(composition):
    for name in ("pdf_line", "pdf_formula", "pdf_same_style_characters"):
        value = getattr(composition, name, None)
        if value:
            return value.pdf_character
    return [composition.pdf_character] if composition.pdf_character else []


def join_partial_scientific_tokens(paragraph):
    """Complete parser-split quantities/IDs using only original PDF glyphs.

    A formula slot can own the middle of a decimal range or an identifier's
    final digit. Translating the neighbouring pieces independently cannot
    preserve that logical token. Only spans touching an existing formula are
    joined; unrelated prose, punctuation and normal numbers stay unchanged.
    """
    from babeldoc.format.pdf.document_il import Box, PdfFormula, PdfParagraphComposition
    parts = paragraph.pdf_paragraph_composition
    if not any(p.pdf_formula for p in parts):
        return
    atoms, offsets, tokens, cursor = [], [], [], 0
    size = paragraph.pdf_style.font_size if paragraph.pdf_style else 0
    previous = None
    for part in parts:
        children = ([part] if part.pdf_formula or not composition_chars(part) else
                    [PdfParagraphComposition(pdf_character=c) for c in composition_chars(part)])
        for child in children:
            child_chars = composition_chars(child)
            token = ''.join(c.char_unicode or '' for c in child_chars)
            first = next((c for c in child_chars if (c.char_unicode or '').strip()), None)
            # Extraction can omit a visible word gap. This separator only guides
            # token matching; the original glyphs and their order stay untouched.
            if (previous and first and tokens and tokens[-1][-1:].isalnum()
                    and token[:1].isalnum() and previous.box and first.box and size
                    and (abs(first.box.y-previous.box.y) < size*.2
                         or (abs(first.box.y-previous.box.y) < size*.7
                             and any(c.pdf_style and (c.pdf_style.font_size or size) < size*.85
                                     for c in (previous, first))))
                    and first.box.x-previous.box.x2 > size*.22):
                tokens.append(' ')
                cursor += 1
            atoms.append(child)
            offsets.append((cursor, cursor + len(token)))
            tokens.append(token)
            cursor += len(token)
            if token:
                previous = next((c for c in reversed(child_chars)
                                 if (c.char_unicode or '').strip()), None)
    text = ''.join(tokens)
    number = r'[-+\u2212]?\d+(?:\.\d+)?(?:[eE][-+\u2212]?\d+)?'
    identifier = r'[A-Za-z][A-Za-z0-9]*\d[A-Za-z0-9]*(?![A-Za-z0-9_])'
    # A unit can touch a number in the extracted IL even when its PDF glyphs
    # have a word gap. Never backtrack into a decimal/range just to exclude it.
    quantity = (number + r'(?:[\u2212\u2013-]' + number + r')?[%\uff05]?'
                r'(?![0-9_]|\.\d|[eE][-+\u2212]?\d|[\u2212\u2013-]\d)')
    pattern = r'(?<![A-Za-z0-9_.])(?:' + identifier + '|' + quantity + ')'
    # The exceptional case is a single native slot straddling two partial
    # decimals. Do not re-tokenize intact uncertainty values in old caches.
    broken_centres = {a for part,(a,b) in zip(atoms,offsets) if part.pdf_formula and
                      re.fullmatch(r'\d+\s*±\s*\d+',text[a:b]) and text[:a].endswith('.') and
                      re.match(r'\.\d',text[b:])}
    compound = [m for m in re.finditer(r'(?<![A-Za-z0-9_.])'+number+r'\s*±\s*'+number+r'(?![0-9_.])',text)
                if any(m.start()<a<m.end() for a in broken_centres)] if broken_centres else []
    matches = [m for m in re.finditer(pattern,text) if not any(c.start()<m.end() and m.start()<c.end() for c in compound)]
    groups = []
    for match in sorted(matches + compound,key=lambda m:m.start()):
        members = {i for i, (a, b) in enumerate(offsets) if a < match.end() and b > match.start()}
        formulas = [i for i in members if atoms[i].pdf_formula]
        if not formulas or len(members) <= 1:
            continue
        def spills_outside_token(i):
            a, b = offsets[i]
            before, after = text[a:match.start()].strip(), text[match.end():b].strip()
            # A native slot can already own the unit prefix after the fraction.
            # Keep that slot whole; do not consume any following prose glyphs.
            unit_tail = (after in {'μ', 'µ'} and a > match.start() and
                         re.fullmatch(r'[-+−]?\d+\.\d+', match[0]) and
                         re.fullmatch(r'\d+', text[a:match.end()]))
            # A formula can own the equals sign and just the integral part.
            # Complete the decimal in situ; never absorb a larger equation.
            assignment = (before == '=' and not after and
                          re.fullmatch(r'[-+−]?\d+\.\d+', match[0]) and
                          re.fullmatch(r'[-+−]?\d+', text[match.start():b]))
            return (before and not assignment) or (after and not unit_tail)

        if any(spills_outside_token(i) for i in formulas):
            continue  # Never split a larger pre-existing equation to complete a token.
        chars = [c for i in sorted(members) for c in composition_chars(atoms[i])]
        painted = [c for c in chars if (c.char_unicode or '').strip()]
        if (any(c.vertical or not c.box for c in painted)
                or len({c.xobj_id for c in painted}) > 1):
            continue
        bases = [c.box.y for c in painted if c.pdf_style and size
                 and (c.pdf_style.font_size or 0) >= size*.85]
        if bases and max(bases)-min(bases) > size*.4:
            continue  # Paint order alone cannot join tokens across lines/columns.
        # A raised reference after a regular word is not the numeric suffix
        # of an identifier. Leave the prose translatable and retain the glyphs.
        word_number = re.fullmatch(r'([A-Z]?[a-z]{2,})(\d{1,3})', match[0])
        if bases and word_number and word_number[1].lower() not in {'sin', 'cos', 'tan', 'exp', 'log', 'ln'}:
            scripts = [c for i in formulas for c in composition_chars(atoms[i])
                       if (c.char_unicode or '').strip()]
            if scripts and all(c.char_unicode.isdigit() and c.pdf_style and c.box
                               and (c.pdf_style.font_size or size) < size*.85
                               and c.box.y-max(bases) >= size*.15 for c in scripts):
                continue
        if size and any(b.box.x-a.box.x2 > size*1.5 or b.box.x < a.box.x-size*.25
                        for a, b in zip(painted, painted[1:])):
            continue
        for group in groups[:]:
            if members & group:
                members |= group
                groups.remove(group)
        groups.append(members)
    if not groups:
        return
    owners = {i:g for g in groups for i in g}
    result = []
    for i, part in enumerate(atoms):
        group = owners.get(i)
        if group is None:
            result.append(part)
            continue
        if i != min(group):
            continue
        selected = [atoms[j] for j in sorted(group)]
        chars = [c for p in selected for c in composition_chars(p)]
        originals = [p.pdf_formula for p in selected if p.pdf_formula]
        boxes = [c.box for c in chars if c.box] + [f.box for f in originals if f.box]
        box = Box(min(b.x for b in boxes), min(b.y for b in boxes),
                  max(b.x2 for b in boxes), max(b.y2 for b in boxes))
        anchor = originals[0]
        result.append(PdfParagraphComposition(pdf_formula=PdfFormula(box=box, pdf_character=chars,
            pdf_curve=[c for f in originals for c in f.pdf_curve],
            pdf_form=[o for f in originals for o in f.pdf_form], x_offset=0,
            y_offset=box.y-anchor.box.y+(anchor.y_offset or 0), x_advance=0)))
    paragraph.pdf_paragraph_composition = result


def protect_math(paragraph, fonts):
    """Keep embedded glyph IDs, including fonts whose Unicode map is invalid."""
    from babeldoc.format.pdf.document_il import Box, PdfFormula, PdfParagraphComposition
    join_partial_scientific_tokens(paragraph)
    compositions = paragraph.pdf_paragraph_composition
    chars = [c for part in compositions if not part.pdf_formula for c in composition_chars(part)]
    all_chars = [c for part in compositions for c in composition_chars(part)]
    # Existing formula runs may own the subscript and its trailing space.
    # Removing them would turn 'RuO' + '2 ' + 'film' into 'RuOfilm'.
    text = "".join(c.char_unicode or "" for c in all_chars)
    protected = set()
    cursor = 0
    for c in chars:
        token = c.char_unicode or ""
        name = fonts.get((c.xobj_id, c.pdf_style.font_id),
                         fonts.get(c.pdf_style.font_id, "")) if c.pdf_style else ""
        if re.search(r"mth|math|symbol|cmex|cmsy|advp4c", name, re.I) or re.search(r"[α-ωΑ-Ω∑∫√≤≥±×÷⋉⋊₀-₉⁰-⁹]", token):
            protected.add(id(c))
        cursor += len(token)
    # Element symbols, numerical powers and small baseline-shifted characters
    # must survive model translation with their original case and geometry.
    spans = list(re.finditer(r"\b(?:tCo|tTb|Ta|Pt|Co|Tb|Al|SiO\d*|Fe|Ni|RuO\d*)\b|[\ufb00-\ufb06]{3,}", text))
    # Recognize stoichiometric words, including a script *between* elements
    # (Mn3Sn), before separating pre-existing formula compositions. Validate
    # element symbols so ordinary labels such as Figure2 do not become math.
    elements = set("H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn "
                   "Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La "
                   "Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi "
                   "Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt "
                   "Ds Rg Cn Nh Fl Mc Lv Ts Og".split())
    for match in re.finditer(r"\b(?:[A-Z][a-z]?[0-9₀-₉]*)+\b", text):
        if re.search(r"[0-9₀-₉]", match[0]) and all(
                symbol in elements for symbol in re.findall(r"[A-Z][a-z]?", match[0])):
            spans.append(match)
    cursor = 0
    for c in all_chars:
        length = len(c.char_unicode or "")
        if any(m.start() < cursor + length and m.end() > cursor for m in spans):
            protected.add(id(c))
        cursor += length
    base_size = paragraph.pdf_style.font_size if paragraph.pdf_style else 0
    for c in chars:
        # Some publishers paint a microscopic ASCII space between every word.
        # Its size alone is not evidence of a subscript. Existing formula runs
        # (including their internal spaces) are not part of this pass.
        if (c.pdf_style and base_size and c.pdf_style.font_size < base_size * .8
                and c.char_unicode != ' '):
            protected.add(id(c))
    if not protected:
        paragraph.pdf_paragraph_composition = merge_formula_runs(compositions, base_size)
        for part in paragraph.pdf_paragraph_composition:
            if part.pdf_formula:
                normalize_formula_baseline(part.pdf_formula, base_size)
        return 0
    result = []
    count = 0
    for part in compositions:
        if part.pdf_formula or not composition_chars(part):
            result.append(part)
            continue
        group, state = [], None
        def flush():
            nonlocal count
            if not group:
                return
            if state:
                boxes = [(c.visual_bbox.box if c.visual_bbox else c.box) for c in group if c.box]
                box = Box(min(b.x for b in boxes), min(b.y for b in boxes), max(b.x2 for b in boxes), max(b.y2 for b in boxes))
                neighbors = [c for c in chars if id(c) not in protected and c.box and c.pdf_style
                             and c.pdf_style.font_size >= base_size * .9
                             and abs((c.box.y+c.box.y2-box.y-box.y2)/2) < base_size]
                nearest = min(neighbors, key=lambda c: (abs(c.box.y-box.y),
                    min(abs(c.box.x2-box.x), abs(c.box.x-box.x2))), default=None)
                offset = box.y - nearest.box.y if nearest else 0
                result.append(PdfParagraphComposition(pdf_formula=PdfFormula(box=box, pdf_character=list(group),
                    x_offset=0, y_offset=offset, x_advance=0)))
                count += 1
            else:
                result.extend(PdfParagraphComposition(pdf_character=c) for c in group)
        for char in composition_chars(part):
            wanted = id(char) in protected
            if group and wanted != state:
                flush()
                group = []
            state = wanted
            group.append(char)
        flush()
    paragraph.pdf_paragraph_composition = merge_formula_runs(result, base_size)
    for part in paragraph.pdf_paragraph_composition:
        if part.pdf_formula:
            normalize_formula_baseline(part.pdf_formula, base_size)
    return count


def repair_cached_chemical_scripts(page, source_words, source_characters=()):
    """Reattach split scripts only with source-word and original-glyph evidence."""
    from babeldoc.format.pdf.document_il import Box, PdfFormula, PdfParagraphComposition
    templates = {}
    for word, box in source_words:
        match = re.fullmatch(r"((?:[A-Z][a-z]?)+)([0-9]+)[,.;]?", word)
        if not match:
            continue
        group = [c for c in source_characters if c.box and c.pdf_style
                 and box[0] - .5 <= (c.box.x+c.box.x2)/2 <= box[2] + .5
                 and box[1] - .5 <= c.box.y <= box[3] + .5]
        group.sort(key=lambda c: c.box.x)
        if "".join(c.char_unicode or "" for c in group).rstrip(",.;") != match[1] + match[2]:
            continue
        script = group[len(match[1])]
        if script.pdf_style.font_size < group[0].pdf_style.font_size * .8:
            templates.setdefault((match[1], match[2], script.pdf_style.font_id),
                                 (group[:len(match[1])], script))
    for paragraph in page.pdf_paragraph:
        for part in paragraph.pdf_paragraph_composition:
            f = part.pdf_formula
            if not f or f.pdf_curve or f.pdf_form:
                continue
            chars = f.pdf_character
            text = "".join(c.char_unicode or "" for c in chars)
            for match in re.finditer(r"\b((?:[A-Z][a-z]?)+)([0-9]+)\b", text):
                if any(len(c.char_unicode or "") != 1 for c in chars):
                    continue
                group = chars[match.start():match.end()]
                script = group[len(match[1]):]
                if not all(c.box and c.pdf_style for c in group):
                    continue
                if script[0].pdf_style.font_size >= group[0].pdf_style.font_size * .8:
                    continue
                key = (match[1], match[2], script[0].pdf_style.font_id)
                templates.setdefault(key, (group[:len(match[1])], script[0]))
    repaired = 0
    for paragraph in page.pdf_paragraph:
        result = []
        for part in paragraph.pdf_paragraph_composition:
            f = part.pdf_formula
            chars = f.pdf_character if f else []
            text = "".join(c.char_unicode or "" for c in chars)
            match = re.fullmatch(r"([0-9]+)([\s,.;]*)", text)
            if not match or not result or f.pdf_curve or f.pdf_form:
                result.append(part)
                continue
            previous = result[-1].pdf_same_style_unicode_characters
            anchor = chars[0]
            if not previous or not anchor.box or not anchor.pdf_style:
                result.append(part)
                continue
            candidates = []
            for (base, digits, font), template in templates.items():
                if digits != match[1] or font != anchor.pdf_style.font_id:
                    continue
                words = [(word, box) for word, box in source_words
                         if word.strip(".,;:()[]") == base + digits
                         and box[0] <= anchor.box.x <= box[2] + 1
                         and box[1] - 1 <= anchor.box.y <= box[3] + 1]
                positions = list(re.finditer(r"(?<![A-Za-z])" + re.escape(base) + r"(?![A-Za-z0-9])", previous.unicode or ""))
                if words and len(positions) == 1:
                    candidates.append((template, positions[0]))
            if len(candidates) != 1:
                result.append(part)
                continue
            (base_chars, old_anchor), position = candidates[0]
            ratio = anchor.pdf_style.font_size / old_anchor.pdf_style.font_size
            cloned = copy.deepcopy(base_chars)
            def transform(box):
                return Box(anchor.box.x + (box.x-old_anchor.box.x)*ratio,
                           anchor.box.y + (box.y-old_anchor.box.y)*ratio,
                           anchor.box.x + (box.x2-old_anchor.box.x)*ratio,
                           anchor.box.y + (box.y2-old_anchor.box.y)*ratio)
            for char in cloned:
                char.box = transform(char.box)
                if char.visual_bbox and char.visual_bbox.box:
                    char.visual_bbox.box = transform(char.visual_bbox.box)
                char.pdf_style.font_size *= ratio
            digits_chars = chars[:len(match[1])]
            group = cloned + digits_chars
            boxes = [c.box for c in group]
            formula = PdfFormula(box=Box(min(b.x for b in boxes), min(b.y for b in boxes),
                max(b.x2 for b in boxes), max(b.y2 for b in boxes)), pdf_character=group,
                x_offset=0, y_offset=0, x_advance=0)
            normalize_formula_baseline(formula, paragraph.pdf_style.font_size)
            prefix, suffix = copy.copy(previous), copy.copy(previous)
            prefix.unicode, suffix.unicode = previous.unicode[:position.start()], previous.unicode[position.end():]
            result.pop()
            if prefix.unicode:
                result.append(PdfParagraphComposition(pdf_same_style_unicode_characters=prefix))
            result.append(PdfParagraphComposition(pdf_formula=formula))
            if suffix.unicode:
                result.append(PdfParagraphComposition(pdf_same_style_unicode_characters=suffix))
            if match[2].strip():
                rest = copy.copy(previous)
                rest.unicode = match[2]
                result.append(PdfParagraphComposition(pdf_same_style_unicode_characters=rest))
            repaired += 1
        paragraph.pdf_paragraph_composition = result
    return repaired


def merge_formula_runs(parts, size):
    """Keep adjacent equation pieces together across font/style boundaries."""
    from babeldoc.format.pdf.document_il import Box, PdfFormula, PdfParagraphComposition
    if not size or not any(p.pdf_formula for p in parts):
        return parts
    for part in parts:
        formula = part.pdf_formula
        if not formula or getattr(formula, "_lf_caption_marker", False):
            continue
        # Parser formula boxes may omit late-painted scripts. Expand from
        # original glyphs, never from guessed Unicode or a replacement font.
        boxes = [formula.box] if formula.box else []
        for char in formula.pdf_character:
            if char.box:
                boxes.append(char.box)
            if char.visual_bbox and char.visual_bbox.box:
                boxes.append(char.visual_bbox.box)
        boxes.extend(item.box for item in [*formula.pdf_curve, *formula.pdf_form] if item.box)
        if boxes:
            box = Box(min(b.x for b in boxes), min(b.y for b in boxes),
                      max(b.x2 for b in boxes), max(b.y2 for b in boxes))
            if formula.box:
                formula.y_offset = (formula.y_offset or 0) + box.y - formula.box.y
            formula.box = box
    if any(p.pdf_formula for p in parts):
        # Native parser lines can still contain the equation's base characters.
        # Expose their original glyphs to the existing word/geometry guards so
        # a separate exponent cannot wrap independently from its base.
        parts = [child for part in parts for child in (
            [PdfParagraphComposition(pdf_character=c) for c in composition_chars(part)]
            if not part.pdf_formula and composition_chars(part) else [part])]
    blocked = set()
    offsets, offset, tokens, previous = [], 0, [], None
    for part in parts:
        char = part.pdf_character
        # Text runs can be painted in a different order from the expression.
        # Do not mistake spatially separated identifiers for a prose word.
        if previous and char and previous.box and char.box and (
                abs(previous.box.y-char.box.y) > size*.35
                or char.box.x-previous.box.x2 > size*.35
                or char.box.x < previous.box.x):
            tokens.append("\ufffc")
            offset += 1
        token = part.pdf_character.char_unicode or "" if part.pdf_character else "\ufffc"
        offsets.append((offset, offset + len(token)))
        tokens.append(token)
        offset += len(token)
        previous = char
    text = "".join(tokens)
    for match in re.finditer(r"[A-Za-z]+", text):
        # Uppercase mathematical operators applied to an argument (SO(2),
        # SU(n), O(n), ...) may straddle already protected argument glyphs.
        # Merely being uppercase is insufficient: prose acronyms stay text.
        operator = (match[0].isupper() and len(match[0]) <= 3
                    and text[match.end():].lstrip().startswith(("(", "[", "{")))
        if len(match[0]) >= 2 and not operator and match[0] not in {"nm", "mm", "cm", "ns", "ms", "sin", "cos", "exp", "ln"}:
            blocked.update(i for i, (a, b) in enumerate(offsets) if a < match.end() and b > match.start())
    # Sentence punctuation and single-letter prose labels are boundaries, not
    # evidence of a mathematical attachment (e.g. a citation followed by d,).
    for match in re.finditer(r"[.,;:!?]|(?<![A-Za-z])[A-Za-z](?=\s*,)", text):
        blocked.update(i for i, (a, b) in enumerate(offsets) if a < match.end() and b > match.start())
    # A unit exponent next to a grouped prose value must not acquire just
    # the last three digits across the punctuation boundary above.
    for match in re.finditer(r'(?<!\d)\d{1,3}(?:,\d{3})+(?!\d)', text):
        blocked.update(i for i, (a, b) in enumerate(offsets) if a < match.end() and b > match.start())
    for i, part in enumerate(parts):
        f = part.pdf_formula
        if not f:
            continue
        # A raised reference after an author citation is not the integer
        # part of the measurement which starts the following clause.
        raised_digits = ((f.y_offset or 0) > 0 and not f.pdf_curve and not f.pdf_form
                         and all(c.pdf_style and (c.pdf_style.font_size or size) < size*.85
                                 for c in f.pdf_character)
                         and re.fullmatch(r'\d+(?:[,–-]\d+)*', ''.join(
                             c.char_unicode or '' for c in f.pdf_character).strip()))
        author_citation = raised_digits and re.search(r'\bet\s+al\.\s*[,;:]?\s*$', text[max(0, offsets[i][0]-24):offsets[i][0]], re.I)
        if getattr(f, "_lf_caption_marker", False) or author_citation:
            blocked.add(i)
        else:
            # Runtime markers do not survive every cache format, and the late
            # rule-attachment pass has no font map. Conservatively leave a
            # baseline single letter followed by prose punctuation independent.
            chars = [c for c in f.pdf_character if (c.char_unicode or "").strip()]
            following = "".join(c.char_unicode or "" for p in parts[i+1:i+4] for c in composition_chars(p)).lstrip()
            if (len(chars) == 1 and re.fullmatch(r"[a-z]", chars[0].char_unicode or "")
                    and chars[0].pdf_style and (chars[0].pdf_style.font_size or 0) >= size*.85
                    and following.startswith((",", ".", ";", ":"))):
                blocked.add(i)
    def bounds(part):
        if part.pdf_formula:
            return part.pdf_formula.box
        char = part.pdf_character
        return (char.visual_bbox.box if char.visual_bbox else char.box) if char else None
    def adjacent(a, b):
        if a is None or b is None:
            return False
        return (b.x2 >= a.x - size * .65 and b.x <= a.x2 + size * .65
                and min(a.y2, b.y2) >= max(a.y, b.y) - size * .3)
    def combine(group):
        if len(group) == 1 and group[0].pdf_formula:
            return group[0]
        boxes = [bounds(p) for p in group]
        original = [p.pdf_formula for p in group if p.pdf_formula]
        anchor = original[0]
        box = Box(min(b.x for b in boxes), min(b.y for b in boxes), max(b.x2 for b in boxes), max(b.y2 for b in boxes))
        chars = [c for p in group for c in composition_chars(p)]
        # Preserve original PDF paint order when supplied by the parser. Never
        # sort glyphs by x/y: nested scripts and overprints are not linear text.
        ordered = iter(sorted((c for c in chars if c.render_order is not None),
                              key=lambda c: (c.render_order, c.sub_render_order or 0)))
        # Inferred spaces have no paint order. Leave their slots intact while
        # restoring the relative paint order of every original glyph.
        chars = [next(ordered) if c.render_order is not None else c for c in chars]
        return PdfParagraphComposition(pdf_formula=PdfFormula(
            box=box, pdf_character=chars,
            pdf_curve=[c for f in original for c in f.pdf_curve],
            pdf_form=[f for formula in original for f in formula.pdf_form],
            x_offset=0, y_offset=box.y-anchor.box.y+(anchor.y_offset or 0), x_advance=0))

    def compatible(indices):
        group = [parts[i] for i in indices]
        chars = [c for p in group for c in composition_chars(p)]
        if any(c.vertical for c in chars) or len({c.xobj_id for c in chars if c.xobj_id is not None}) > 1:
            return False
        graphic = any(p.pdf_formula and (p.pdf_formula.pdf_curve or p.pdf_formula.pdf_form) for p in group)
        bases = [c.box.y for c in chars if c.box and c.pdf_style and
                 (c.char_unicode or "").strip() and (c.pdf_style.font_size or 0) >= size*.85]
        if bases and max(bases)-min(bases) > size*.4:
            # Existing stacked/ruled formulas retain the old formula-to-formula
            # path, but must not acquire ordinary text from the next line.
            return graphic and all(p.pdf_formula for p in group)
        return True

    result, run = [], []
    def flush_run():
        if not run:
            return
        # Connected spatial components inside a prose-delimited run. Membership
        # is independent of parser composition order, including late scripts.
        components = [{i} for i in run]
        for a, i in enumerate(run):
            for j in run[a+1:]:
                if not adjacent(bounds(parts[i]), bounds(parts[j])):
                    continue
                left = next(g for g in components if i in g)
                right = next(g for g in components if j in g)
                if left is right or not compatible(left | right):
                    continue
                left.update(right)
                components.remove(right)
        owners = {i:g for g in components for i in g}
        for i in run:
            group = owners[i]
            if not any(parts[j].pdf_formula for j in group):
                result.append(parts[i])
            elif i == min(group):
                result.append(combine([parts[j] for j in sorted(group)]))
    for i, part in enumerate(parts):
        if i in blocked or bounds(part) is None:
            flush_run()
            run = []
            result.append(part)
        else:
            run.append(i)
    flush_run()
    return result


def _formula_with(formula, chars):
    """沿用原公式，只换字形并重算外框与基线偏移。"""
    from linguafloat.document_geometry import union
    result = copy.copy(formula)
    result.pdf_character = list(chars)
    result.box = union([b for c in chars for b in (c.box, c.visual_bbox.box if c.visual_bbox else None) if b]
                       + [c.box for c in formula.pdf_curve or () if c.box])
    result.y_offset = (formula.y_offset or 0) + result.box.y - formula.box.y
    return result


def _single_parts(paragraph):
    """正文拆成单字，公式保持整体，便于按字移动。"""
    from babeldoc.format.pdf.document_il import PdfParagraphComposition as Part
    return [child for part in paragraph.pdf_paragraph_composition for child in (
        [Part(pdf_character=c) for c in composition_chars(part)]
        if not part.pdf_formula and composition_chars(part) else [part])]


def release_blank_formulas(paragraph):
    """不是公式的“公式”还给正文：只含空格的，以及修饰后面单词的单个约等号。

    前者会让整段放弃整句翻译；后者（“expect ∼ a single event”）藏在标记里，模型不知道它是“约”。
    """
    from babeldoc.format.pdf.document_il import PdfParagraphComposition as Part
    result, count = [], 0
    source = paragraph.pdf_paragraph_composition
    for index, part in enumerate(source):
        f = part.pdf_formula
        text = ''.join(c.char_unicode or '\ufffc' for c in f.pdf_character) if f and not f.pdf_curve and not f.pdf_form else '\ufffc'
        follow = ''
        if text.strip() in {'~', '∼', '≈'}:
            for later in source[index+1:index+12]:
                if later.pdf_formula:
                    break
                follow += ''.join(c.char_unicode or '' for c in composition_chars(later))
        if text and not text.strip() or re.match(r'\s*(?:a|an|the|[A-Za-z]{3,})\s', follow):
            result.extend(Part(pdf_character=c) for c in f.pdf_character)
            count += 1
        else:
            result.append(part)
    if count:
        paragraph.pdf_paragraph_composition = result
    return count


def reattach_hats(paragraph):
    """把 ˆ、波浪号、上横线放回它压着的字母上，如 v̂、Ê、Ṽ。

    有的 PDF 先写完一行再补画 ˆ，读出来的顺序与字母相隔很远，只能按坐标认领。
    找不到唯一的字母时原样不动。波浪号还可能是“约”，人名里也有 ñ，
    所以 ˆ 以外的符号只认明显高于字母基线、且压在非正文字体变量上的；˚ 只认 A（单位 Å）。
    """
    from babeldoc.format.pdf.document_il import PdfFormula, PdfParagraphComposition as Part
    size = paragraph.pdf_style.font_size if paragraph.pdf_style else 0
    if not size or paragraph.vertical or not any(
            (c.char_unicode or ' ') in _OVER_MARKS+'˚' for p in paragraph.pdf_paragraph_composition for c in composition_chars(p)):
        return 0
    parts, count = _single_parts(paragraph), 0
    hats = [c for p in parts for c in composition_chars(p) if (c.char_unicode or ' ') in _OVER_MARKS+'˚' and c.box]
    for hat in hats:
        order = [(p, c) for p in parts for c in composition_chars(p)]
        at = next(i for i, (_, c) in enumerate(order) if c is hat)
        middle, owners = (hat.box.x+hat.box.x2)/2, []
        for i, (p, c) in enumerate(order):
            if (not c.box or c.vertical or c.xobj_id != hat.xobj_id or len(c.char_unicode or '') != 1 or not c.char_unicode.isalpha()
                    or c.char_unicode in _OVER_MARKS or hat.char_unicode == '˚' and c.char_unicode != 'A'):
                continue
            em = c.pdf_style.font_size if c.pdf_style and c.pdf_style.font_size else size
            if hat.char_unicode not in 'ˆ˚' and (hat.box.y-c.box.y < em*.1 or not c.pdf_style
                                            or c.pdf_style.font_id == paragraph.pdf_style.font_id):
                continue
            if (abs((c.box.x+c.box.x2)/2-middle) <= max(em*.2, (c.box.x2-c.box.x)*.45)
                    and -em*(.25 if hat.char_unicode == '˚' else .1) <= hat.box.y-c.box.y <= em*.45):
                owners.append((i, p, c))
        if len(owners) != 1:
            continue
        i, owner, base = owners[0]
        home = order[at][0]
        if home is owner and owner.pdf_formula and i == at+1:
            continue
        if any(p.pdf_formula and (p.pdf_formula.pdf_form or getattr(p.pdf_formula, '_lf_caption_marker', False)) for p in (home, owner)):
            continue
        # 补画造成的跨栏大空格一并去掉，否则公式外框会被撑到整栏宽。
        gaps = [c for j, (p, c) in enumerate(order) if abs(j-at) == 1 and p is home and c.box
                and not (c.char_unicode or '').strip() and c.box.x2-c.box.x > size*1.5]
        if home.pdf_formula:
            left = [c for c in home.pdf_formula.pdf_character if c is not hat and not any(c is g for g in gaps)]
            if any((c.char_unicode or '').strip() for c in left):
                home.pdf_formula = _formula_with(home.pdf_formula, left)
            elif home is not owner:
                position = next(k for k, p in enumerate(parts) if p is home)
                parts[position:position+1] = [Part(pdf_character=c) for c in left]
        else:
            position = next(k for k, p in enumerate(parts) if p is home)
            blank = lambda k: 0 <= k < len(parts) and parts[k].pdf_character and not (parts[k].pdf_character.char_unicode or '').strip()
            del parts[position:position+2 if blank(position-1) and blank(position+1) else position+1]
        if owner.pdf_formula:
            chars = [c for c in owner.pdf_formula.pdf_character if c is not hat]
            k = next(k for k, c in enumerate(chars) if c is base)
            owner.pdf_formula = _formula_with(owner.pdf_formula, chars[:k]+[hat]+chars[k:])
        else:
            formula = PdfFormula(box=copy.copy(base.box), pdf_character=[base], x_offset=0, y_offset=0, x_advance=0)
            owner.pdf_formula, owner.pdf_character = _formula_with(formula, [hat, base]), None
        count += 1
    if count:
        paragraph.pdf_paragraph_composition = parts
    return count


def attach_script_bases(paragraph):
    """紧挨着公式的变量字母并入公式，如 H|pol、Q|ave、C₂ᵧ|tk|(Γ−Y)、O|k = k。

    这些字母留在正文时，角标或等式就成了没有主人的公式：换行时与字母分开，
    高低也无从对齐。只认与正文不同字体、至多三个字母的一小段；化学式等正文字体不动。
    """
    size = paragraph.pdf_style.font_size if paragraph.pdf_style else 0
    if not size or paragraph.vertical or not any(p.pdf_formula for p in paragraph.pdf_paragraph_composition):
        return 0
    body, parts, count = paragraph.pdf_style.font_id, _single_parts(paragraph), 0
    plain = lambda f: f and f.box and f.pdf_character and not f.pdf_form and not getattr(f, '_lf_caption_marker', False)
    for i in range(len(parts)-1, 0, -1):
        f = parts[i].pdf_formula
        first = next((c for c in f.pdf_character if (c.char_unicode or '').strip()), None) if plain(f) else None
        if first is None or not first.box or first.vertical or not first.pdf_style:
            continue
        script = (first.pdf_style.font_size or size) < size*.85
        if not script and (first.char_unicode not in '=≠<>≤≥≈∈(' or first.char_unicode == '(' and first.pdf_style.font_id == body):
            continue
        run, right, k = [], first, i-1
        while k >= 0 and len(run) < 4:
            c = parts[k].pdf_character
            if (not c or not c.box or not c.pdf_style or len(c.char_unicode or '') != 1 or not c.char_unicode.isalpha()
                    or c.pdf_style.font_id == body or abs((c.pdf_style.font_size or 0)-size) > size*.1
                    or c.xobj_id != first.xobj_id
                    or not -size*.3 < right.box.x-c.box.x2 < size*(.2 if script or run else .45)
                    or abs(right.box.y-c.box.y) > size*.7):
                break
            run.insert(0, c)
            right, k = c, k-1
        if not run or len(run) > 3:
            continue
        joined = _formula_with(f, run+list(f.pdf_character))
        # 字母左边也紧贴着公式（C₂ᵧ|tk）时，三段本是一个式子。
        owner = parts[k].pdf_formula if k >= 0 else None
        last = next((c for c in reversed(owner.pdf_character) if (c.char_unicode or '').strip()), None) if plain(owner) else None
        if (last is not None and last.box and owner.pdf_character[-1] is last and last.xobj_id == first.xobj_id
                and -size*.3 < run[0].box.x-last.box.x2 < size*.2 and abs(run[0].box.y-last.box.y) < size*.7):
            joined.pdf_curve = [*owner.pdf_curve, *joined.pdf_curve]
            joined = _formula_with(joined, [*owner.pdf_character, *joined.pdf_character])
            parts[k].pdf_formula = None
        parts[i].pdf_formula = joined
        normalize_formula_baseline(joined, size)
        for part in parts[k+1:i]:
            part.pdf_character = None
        count += 1
    if count:
        paragraph.pdf_paragraph_composition = [p for p in parts if p.pdf_formula or composition_chars(p)]
    return count


def anchor_lone_scripts(paragraph):
    """单独成段的角标按紧邻的正常大小字符定高低，如 Co|₁/₄|TaSe₂。

    引擎要求角标与邻字的字框重叠六成以上，找不到就把偏移记成 0，下标便被抬成上标。
    """
    size = paragraph.pdf_style.font_size if paragraph.pdf_style else 0
    if not size or paragraph.vertical:
        return 0
    order = [(p, c) for p in paragraph.pdf_paragraph_composition for c in composition_chars(p)
             if c.box and (c.char_unicode or '').strip()]
    count = 0
    for part in paragraph.pdf_paragraph_composition:
        f = part.pdf_formula
        if not f or not f.box or f.pdf_form or f.pdf_curve or getattr(f, '_lf_caption_marker', False):
            continue
        at = [i for i, (p, _) in enumerate(order) if p is part]
        if not at or any(not order[i][1].pdf_style or (order[i][1].pdf_style.font_size or size) >= size*.85 for i in at):
            continue
        near = []
        for i, gap in ((at[0]-1, lambda c: order[at[0]][1].box.x-c.box.x2), (at[-1]+1, lambda c: c.box.x-order[at[-1]][1].box.x2)):
            if 0 <= i < len(order):
                c = order[i][1]
                if (c.pdf_style and abs((c.pdf_style.font_size or 0)-size) <= size*.1 and c.xobj_id == order[at[0]][1].xobj_id
                        and not c.vertical and c.char_unicode not in _OVER_MARKS+'˚' and -size*.3 < gap(c) < size*.25
                        and abs(c.box.y-order[at[0]][1].box.y) < size*.7):
                    near.append(c.box.y)
        # 左右两边的基线不一致时说不准属于哪一边，不动。
        if near and max(near)-min(near) < size*.1 and abs(f.box.y-near[0]-(f.y_offset or 0)) > size*.1:
            f.y_offset = f.box.y-near[0]
            count += 1
    return count


def join_function_calls(paragraph):
    """“[a|sin|(φ_H)+b]”：函数名夹在两段公式之间时，把函数名、前面的变量和两段公式并成一个式子。

    函数名印成正文字体，拆开后 a 与 sin 之间的间隔会丢掉，读成反正弦 asin。
    """
    size = paragraph.pdf_style.font_size if paragraph.pdf_style else 0
    if not size or paragraph.vertical or not any(p.pdf_formula for p in paragraph.pdf_paragraph_composition):
        return 0
    body, parts, count = paragraph.pdf_style.font_id, _single_parts(paragraph), 0
    plain = lambda f: f and f.box and f.pdf_character and not f.pdf_form and not getattr(f, '_lf_caption_marker', False)
    for i in range(len(parts)-1, 2, -1):
        f = parts[i].pdf_formula
        if not plain(f) or f.pdf_character[0].char_unicode != '(' or not f.pdf_character[0].box:
            continue
        first, k, right = f.pdf_character[0], i-1, f.pdf_character[0]
        run = []

        def take(prose):
            nonlocal k, right
            c = parts[k].pdf_character if k >= 0 else None
            if (not c or not c.box or not c.pdf_style or len(c.char_unicode or '') != 1 or not c.char_unicode.isalpha()
                    or (c.pdf_style.font_id == body) != prose or c.xobj_id != first.xobj_id
                    or abs((c.pdf_style.font_size or 0)-size) > size*.1 or abs(c.box.y-first.box.y) > size*.1
                    or not -size*.3 < right.box.x-c.box.x2 < size*.35):
                return False
            run.insert(0, c)
            k, right = k-1, c
            return True
        while len(run) < 5 and take(True):
            pass
        if ''.join(c.char_unicode for c in run) not in {'sin', 'cos', 'tan', 'cot', 'sinh', 'cosh', 'tanh', 'exp', 'ln', 'log'}:
            continue
        name = len(run)
        while len(run) < name+2 and take(False):
            pass
        # 前面没有变量（“as sin(θ)”）时本来就读得通，不动。
        if len(run) == name:
            continue
        joined = _formula_with(f, run+list(f.pdf_character))
        owner = parts[k].pdf_formula if k >= 0 else None
        last = owner.pdf_character[-1] if plain(owner) else None
        if (last is not None and last.box and (last.char_unicode or '').strip() and last.xobj_id == first.xobj_id
                and -size*.3 < right.box.x-last.box.x2 < size*.35 and abs(last.box.y-first.box.y) < size*.7):
            joined.pdf_curve = [*owner.pdf_curve, *joined.pdf_curve]
            joined = _formula_with(joined, [*owner.pdf_character, *joined.pdf_character])
            parts[k].pdf_formula = None
        parts[i].pdf_formula = joined
        normalize_formula_baseline(joined, size)
        for part in parts[k+1:i]:
            part.pdf_character = None
        count += 1
    if count:
        paragraph.pdf_paragraph_composition = [p for p in parts if p.pdf_formula or composition_chars(p)]
    return count


def page_words(page):
    """本页完整出现过的单词（不含断词的两半），用来确认断词能接成什么。"""
    text = ' '.join(p.unicode or '' for p in page.pdf_paragraph)
    return frozenset(w.lower() for w in re.findall(r'(?<![A-Za-z-])[A-Za-z]{5,}(?![A-Za-z-])', text))


def _closes_in_prose(parts, style):
    """后文中与多出的左括号配对的右括号是否属于正文。

    公式末尾的正文字体右括号稍后也会还给正文，两端须同进同退。
    """
    depth = 1
    for part in parts:
        chars = [c for c in composition_chars(part) if (c.char_unicode or '').strip()]
        for c in chars:
            depth += {'(': 1, ')': -1}.get(c.char_unicode, 0)
            if not depth:
                return not part.pdf_formula or c is chars[-1] and bool(c.pdf_style) and c.pdf_style.font_id == style.font_id
    return False


def release_edge_brackets(paragraph, words=frozenset()):
    """公式两端误收的正文字符还给正文：括号、逗号、冠词 a、“(i.e.”的“(i”和行末断词。

    “along ŷ [Fig. 2(b)]”里的“[”若留在公式 ŷ 内，译文一换语序括号就错位。
    只处理与正文同字体、同字号的字符；words 是本页出现过的单词，用来确认断词。
    """
    from babeldoc.format.pdf.document_il import PdfParagraphComposition as Part
    from linguafloat.document_terms import CONNECTIVES
    style = paragraph.pdf_style
    if style is None or not style.font_size:
        return 0
    pairs, count, result = {')': '(', ']': '['}, 0, []
    operators = {'=', '+', '-', '−', '(', ')', ',', '<', '>', '/', '*'}
    source = paragraph.pdf_paragraph_composition
    for index, part in enumerate(source):
        f = part.pdf_formula
        if (not f or not f.box or f.pdf_form or getattr(f, '_lf_caption_marker', False)
                or any(c.vertical or not c.box or not c.char_unicode for c in f.pdf_character)):
            result.append(part)
            continue
        chars, stack, loose = f.pdf_character, [], set()
        for i, c in enumerate(chars):
            if c.char_unicode in {'(', '['}:
                stack.append(i)
            elif c.char_unicode in pairs:
                if stack and chars[stack[-1]].char_unicode == pairs[c.char_unicode]:
                    stack.pop()
                else:
                    loose.add(i)
        loose.update(stack)
        follow = ''
        for later in source[index+1:]:
            if later.pdf_formula or len(follow) > 40:
                break
            follow += ''.join(c.char_unicode or '' for c in composition_chars(later))
        prose = lambda i: (chars[i].pdf_style and chars[i].pdf_style.font_id == style.font_id
                           and abs((chars[i].pdf_style.font_size or 0)-style.font_size) < style.font_size*.05)
        blank = lambda i: not chars[i].char_unicode.strip()
        whole = ''.join(c.char_unicode for c in chars).strip()
        if (re.fullmatch(r'[A-Za-z]{1,12}-', whole) and all(blank(i) or prose(i) for i in range(len(chars)))
                and (tail := re.match(r'\s*([a-z]{2,})', follow)) and (whole[:-1]+tail[1]).lower() in CONNECTIVES | words):
            # 行末断开的单词（Al-|though）被当成了元素符号。
            result.extend(Part(pdf_character=c) for c in chars)
            count += 1
            continue
        start, end, head, tail = 0, len(chars), False, False
        # 公式前端多出的收尾括号；其间的空格随括号走。
        while start < end and (blank(start) or start in loose and chars[start].char_unicode in pairs and prose(start)):
            head |= not blank(start)
            start += 1
        # 多出的左括号只有在右括号落在正文里时才属于正文，如“(E_g = 1.5 eV at 80 K)”。
        if start < end and start in loose and chars[start].char_unicode == '(' and prose(start) and _closes_in_prose(source[index+1:], style):
            start, head = start+1, True
        start = start if head else 0
        # “Figs. 3(c) and 3(d) Δφ is chosen”：图号与后面的变量是两回事。
        before = ''.join(c.char_unicode or '' for p in source[max(0, index-40):index] for c in composition_chars(p))
        if (label := re.match(r'\s*\d+\s?\([a-z]\)\s+', ''.join(c.char_unicode if len(c.char_unicode) == 1 else '\ufffc' for c in chars))) \
                and label.end() < end and re.search(r'\bFigs?\b[^A-Za-z]*(?:\([a-z]\)|\d|and|[\s.,])*$', before) \
                and all(blank(i) or prose(i) for i in range(label.end())) and not prose(label.end()):
            start, head = label.end(), True
        while end > start:
            i = end-1
            before = next((k for k in range(i-1, start-1, -1) if not blank(k)), None)
            if blank(i):
                pass
            elif i in loose and prose(i):
                tail = True
            elif (chars[i].char_unicode.isdigit() and prose(i) and before is not None and i > start and blank(i-1)
                  and chars[before].char_unicode in ',;' and re.match(r'[A-Z]{2,}', follow)):
                # “[55], 3NN hoppings”：3 是后面缩写 3NN 的一部分。
                tail = True
            elif chars[i].char_unicode in ',;' and prose(i) and before is not None and re.match(r'\s*[A-Za-z]', follow):
                tail = True
            elif (chars[i].char_unicode == 'a' and prose(i) and before is not None and before < i-1
                  and chars[before].char_unicode not in operators-{',', ')'} and re.match(r'\s*[a-z]{3,}', follow)):
                # “∼ a single …”：公式末尾单独的正文字体 a 是冠词。
                tail = True
            elif (re.match(r'\.?[a-z]', follow) and (k := max((k for k in stack if k < i and k >= start), default=None)) is not None
                  and all(prose(j) and (chars[j].char_unicode.islower() or j == k) for j in range(k, len(chars)))):
                end, tail = k, True
                continue
            else:
                break
            end -= 1
        end = end if tail else len(chars)
        # “Ni [001], (b) intrinsic …”：分图标号属于后文，留在公式里会随译文换序而错位。
        text = ''.join(c.char_unicode if len(c.char_unicode) == 1 else '\ufffc' for c in chars[start:end])
        # 标号也可能正好被切在“b”与“)”之间。
        after = ''.join(c.char_unicode for c in chars[end:])+follow
        if ((label := re.search(r'\S(\s*[,;.]\s*(?:and\s+)?\(?[a-z](\)?)\s*)$', text))
                and re.match(r'\s*[A-Za-z]' if label[2] else r'\s*\)\s*[A-Za-z]', after)
                and all(text[:label.start(1)].count(x) == text[:label.start(1)].count(y) for x, y in ('()', '[]'))
                and all(blank(i) or prose(i) for i in range(start+label.start(1), end))):
            end, tail = start+label.start(1), True
        # 冠词 a 与变量 a 的区别：正文字体，后面隔着空格接近似号或另一种字体。
        lead = next((i for i in range(start, end) if not blank(i)), end)
        if (lead+2 < end and chars[lead].char_unicode == 'a' and prose(lead) and blank(lead+1)
                and (k := next((k for k in range(lead+1, end) if not blank(k)), None)) is not None
                and chars[k].char_unicode not in operators and (not chars[k].char_unicode.isalnum() or not prose(k))
                and chars[k].box.x-chars[lead].box.x2 < style.font_size*.6):
            start = k
        elif (article := re.match(r'\s*a\s+(?=[A-Z][a-z]?(?![A-Za-z])|\d)', text)) \
                and start+article.end() < end and all(blank(i) or prose(i) for i in range(start, start+article.end())):
            # “to a Pt host”“a 1-μm-thick channel”“a 2e²/h signal”：隔着空格接元素符号或数字，a 只能是冠词。
            start += article.end()
        if start >= end and any(not blank(i) for i in range(len(chars))) and (head or tail):
            # 整个“公式”只有正文字符和空格，全部还给正文。
            result.extend(Part(pdf_character=c) for c in chars)
            count += 1
            continue
        if start >= end or (start, end) == (0, len(chars)):
            result.append(part)
            continue
        kept = _formula_with(f, chars[start:end])
        glyphs = [c.box for c in chars[start:end]]
        if any(not c.box or c.box.x < min(b.x for b in glyphs)-1 or c.box.x2 > max(b.x2 for b in glyphs)+1 for c in f.pdf_curve or ()):
            result.append(part)  # 横线跨到了要拆出的字符上，不拆
            continue
        result.extend(Part(pdf_character=c) for c in chars[:start])
        result.append(Part(pdf_formula=kept))
        result.extend(Part(pdf_character=c) for c in chars[end:])
        count += 1
    if count:
        paragraph.pdf_paragraph_composition = result
    return count


def join_bracketed_runs(paragraph):
    """同一对括号内只隔着逗号的公式并成一个，如 C₄z(1/2, 1/2, 1/4)；中间最多换一次行。"""
    from babeldoc.format.pdf.document_il import PdfParagraphComposition as Part
    from linguafloat.document_geometry import union
    size = paragraph.pdf_style.font_size if paragraph.pdf_style else 0
    parts = _single_parts(paragraph)
    if not size:
        return 0
    text = lambda p: ''.join(c.char_unicode or '' for c in composition_chars(p))
    usable = lambda p: (p.pdf_formula and p.pdf_formula.box and not p.pdf_formula.pdf_form
                        and not getattr(p.pdf_formula, '_lf_caption_marker', False))
    frame = paragraph.box

    def wrapped(last, box):
        """下一块是否从下一行行首接着上一行行末。"""
        return bool(frame and frame.x2-last.x2 < size*1.5 and box.x-frame.x < size*1.5
                    and size*.5 < (last.y+last.y2-box.y-box.y2)/2 < size*2)

    def last_line(formula):
        """已经跨行的公式返回下半行的外框，否则返回 None。"""
        chars = [c for c in formula.pdf_character if c.box and (c.char_unicode or '').strip()]
        turns = [i for i in range(1, len(chars)) if frame and chars[i-1].box.x-chars[i].box.x > (frame.x2-frame.x)*.55]
        return union([c.box for c in chars[turns[0]:]]) if len(turns) == 1 else None

    def unfolds(formula):
        """跨行并成的公式只有排版时确实能接回一行才可用，否则会横跨整栏。"""
        from types import SimpleNamespace
        from linguafloat.document_formula_boundaries import unfold_inline_wrap
        unit = SimpleNamespace(formular=formula)
        return unfold_inline_wrap(unit, paragraph, size) is not unit

    def element(j):
        """parts[j] 是否属于夹在两块公式之间的元素符号，如 S(|Se|)₆ 里的 Se。"""
        first, last = j, j
        while first > 0 and parts[first-1].pdf_character and text(parts[first-1]).isalpha():
            first -= 1
        while last+1 < len(parts) and parts[last+1].pdf_character and text(parts[last+1]).isalpha():
            last += 1
        name = ''.join(text(p) for p in parts[first:last+1])
        return (re.fullmatch(_ELEMENT, name) and first > 0 and last+1 < len(parts) and text(parts[first-1]).endswith('(')
                and usable(parts[last+1]) and text(parts[last+1]).startswith(')'))

    result, count, i = [], 0, 0
    while i < len(parts):
        part, stop, turned, symbols = parts[i], None, False, 0
        if usable(part):
            depth = text(part).count('(')-text(part).count(')')
            lower = last_line(part.pdf_formula)
            turned = lower is not None
            last, xobj, commas = lower or part.pdf_formula.box, {c.xobj_id for c in composition_chars(part) if (c.char_unicode or '').strip()}, 0
            for j in range(i+1, min(len(parts), i+48) if depth > 0 else 0):
                p, value = parts[j], text(parts[j])
                box = p.pdf_formula.box if p.pdf_formula else p.pdf_character.box if p.pdf_character else None
                symbol = bool(p.pdf_character and value.isalpha() and element(j))
                if not (usable(p) or value and not value.strip(',.… ') or value == ')' or symbol) or box is None:
                    break
                symbols += symbol
                if value.strip():
                    if not (-size*.5 < box.x-last.x2 < size*.8 and min(box.y2, last.y2) > max(box.y, last.y)-size*.3):
                        if turned or not wrapped(last, box):
                            break
                        turned = True
                    xobj.update(c.xobj_id for c in composition_chars(p) if (c.char_unicode or '').strip())
                    last = box
                if len(xobj) > 1:
                    break
                commas += value.count(',')
                depth += value.count('(')-value.count(')')
                if depth <= 0:
                    stop = j if depth == 0 and (usable(p) or value == ')') and (commas or turned or symbols) else None
                    break
        if stop is None:
            result.append(part)
            i += 1
            continue
        group = parts[i:stop+1]
        chars = [c for p in group for c in composition_chars(p)]
        joined = copy.copy(part.pdf_formula)
        joined.pdf_character = chars
        joined.pdf_curve = [c for p in group if p.pdf_formula for c in p.pdf_formula.pdf_curve or ()]
        joined.box = union([p.pdf_formula.box if p.pdf_formula else p.pdf_character.box for p in group])
        joined.y_offset = (part.pdf_formula.y_offset or 0) + joined.box.y - part.pdf_formula.box.y
        if turned and not unfolds(joined):
            result.append(part)
            i += 1
            continue
        result.append(Part(pdf_formula=joined))
        count += 1
        i = stop+1
    if count:
        paragraph.pdf_paragraph_composition = result
    return count


def _enzyme_prefixes(translate_input):
    anchors = {}
    for p in translate_input.placeholders:
        formula = getattr(p, 'formula', None)
        if formula is None:
            continue
        glyphs = ''.join(c.char_unicode or '' for c in formula.pdf_character).strip()
        if re.fullmatch(r'(?:[αβ]-)?[DL]-|[αβ]-', glyphs):
            suffix = translate_input.unicode.partition(p.placeholder)[2]
            if re.match(r'\s*[a-z]{3,}ase\b', suffix, re.I):
                anchors[p.placeholder] = glyphs
    return anchors


def _starts_identifier(text):
    return re.match(r'\s*[A-Za-z]{1,10}\d+[A-Za-z0-9]*\b', STYLE_TAG.sub('',text), re.ASCII) is not None


def _split_crystal_head(source):
    return re.match(r'^\s*(?:the\s+)?crystal structures? of\s*(?:the\s*)?$', STYLE_TAG.sub('',source), re.I)


def _has_crystal_head(text):
    clause=re.split(r'[。！？；;]', STYLE_TAG.sub('',text), maxsplit=1)[0]
    return bool(re.search(r'晶[体體](?:学|學)?(?:三[维維])?[结結][构構]|晶[体體]中.{0,12}[结結][构構]',clause))


def attach_measurement_nucleus(ti, text):
    """Move an intact isotope slot with NMR when Chinese inverts 'spectrum of X'."""
    if not isinstance(text,str) or 'NMR' not in text or '的' not in text:
        return text
    for ph in ti.placeholders:
        formula=getattr(ph,'formula',None)
        if not formula or not re.fullmatch(r'\s*\d{1,3}[A-Z][a-z]?\s*',''.join(c.char_unicode or '' for c in formula.pdf_character)):
            continue
        token=re.escape(ph.placeholder)
        source=re.search(token+r'\s*NMR\s+(?:spectrum|spectra)\s+of\s+([A-Za-z][\w-]*)(?=[,.;:)\s]|$)',ti.unicode)
        if source:
            text=re.sub(token+r'\s*('+re.escape(source[1])+r'\s*的\s*)(?=NMR\b|NMR谱)',
                        lambda m:m[1]+ph.placeholder,text)
    return text


_DECIMAL_PREFIX = re.compile(r'(?<![A-Za-z0-9_.])[-+\u2212]?\d+\.$')
_DECIMAL_HEAD = re.compile(r'^\.\d+(?:[%％])?(?!\d|\s*[,–\-−])')
_EMPTY_STYLE_TAG = re.compile(r"<style\b[^>]*></style>")


def _collapse_empty_styles(text: str) -> str:
    while True:
        updated = _EMPTY_STYLE_TAG.sub('', text)
        if updated == text:
            return updated
        text = updated


def _split_styled_at(text: str, visible_index: int, *, return_open: bool = False):
    """Split text containing <style id='...'> tags at a plain-text index, keeping tags balanced."""
    open_tags: list[str] = []
    vis = 0
    pos = 0
    n = len(text)
    while pos < n and vis < visible_index:
        m = STYLE_TAG.match(text, pos)
        if m:
            tag = m[0]
            if tag.startswith('</'):
                if open_tags:
                    open_tags.pop()
            else:
                open_tags.append(tag)
            pos = m.end()
        else:
            vis += 1
            pos += 1
    # Consume any immediate closing </style> tags so boundaries right after a styled token stay clean.
    while pos < n and open_tags:
        m = STYLE_TAG.match(text, pos)
        if m and m[0].startswith('</'):
            open_tags.pop()
            pos = m.end()
        else:
            break
    head = text[:pos]
    tail = text[pos:]
    synthetic = list(open_tags)
    if open_tags:
        head = head + ('</style>' * len(open_tags))
        tail = ''.join(open_tags) + tail
    head = _collapse_empty_styles(head)
    tail = _collapse_empty_styles(tail)
    if not head or not tail:
        synthetic = []
    if return_open:
        return head, tail, synthetic
    return head, tail


def _split_decimal_prefix(piece: str, *, return_open: bool = False):
    """Detach a trailing decimal integer+dot (even across <style> tags) before a numeric formula."""
    plain = STYLE_TAG.sub('', piece)
    m = _DECIMAL_PREFIX.search(plain)
    if not m:
        return (piece, '', []) if return_open else (piece, '')
    return _split_styled_at(piece, m.start(), return_open=return_open)


def _split_decimal_head(piece: str, *, return_open: bool = False):
    """Detach a leading '.digits' continuation (even across <style> tags) after a digit-ending formula."""
    plain = STYLE_TAG.sub('', piece)
    m = _DECIMAL_HEAD.match(plain)
    if not m:
        return ('', piece, []) if return_open else ('', piece)
    end_vis = m.end()
    # Advance to raw offset of end_vis to check whether a trailing space is literally adjacent
    # (not separated by a newly opening <style> tag).
    vis = 0
    pos = 0
    n = len(piece)
    while pos < n and vis < end_vis:
        sm = STYLE_TAG.match(piece, pos)
        if sm:
            pos = sm.end()
        else:
            vis += 1
            pos += 1
    if pos < n and piece[pos] == ' ':
        end_vis += 1
    return _split_styled_at(piece, end_vis, return_open=return_open)


def _merge_synthetic_seam(left: str, right: str, synthetic_tags: list[str]) -> str:
    """Re-merge synthetic </style><style id='...'> seams created when splitting inside an open style."""
    if not synthetic_tags or not left or not right:
        return left + right
    close_seq = '</style>' * len(synthetic_tags)
    open_seq = ''.join(synthetic_tags)
    l_trim = left.rstrip(' \t')
    l_ws = left[len(l_trim):]
    r_trim = right.lstrip(' \t')
    r_ws = right[:len(right) - len(r_trim)]
    if l_trim.endswith(close_seq) and r_trim.startswith(open_seq):
        return l_trim[:-len(close_seq)] + l_ws + r_ws + r_trim[len(open_seq):]
    return left + right


def _percentage_continuations(ti):
    # A native formula can own the integer while a styled decimal point and
    # the remaining digits live in the following prose run.
    for ph in ti.placeholders:
        formula = getattr(ph, 'formula', None)
        if not formula or not ''.join(c.char_unicode or '' for c in formula.pdf_character)[-1:].isdigit():
            continue
        _, slot, after = ti.unicode.partition(ph.placeholder)
        if slot and (m := re.match(r"(?:<style\b[^>]*>\.</style>|\.)\d+[%％]", after)):
            yield slot, m[0]


def restore_percentage_continuations(ti, text):
    if not isinstance(text, str) or '%' not in ti.unicode and '％' not in ti.unicode:
        return text
    for slot, tail in _percentage_continuations(ti):
        text = text.replace(slot+'0'+tail, slot+tail)
    return text


def _formula_boundaries(translate_input, placeholders):
    """Classify boundaries from the source glyphs, not from translated punctuation."""
    kinds = {}
    for p in placeholders:
        formula = p.formula
        glyphs = ''.join(c.char_unicode or '' for c in formula.pdf_character) if formula else ''
        if not glyphs.strip():
            # Missing glyph data cannot establish that a former decimal is safe to move.
            kinds[p.placeholder] = 'unknown'
            continue
        if (formula.y_offset or 0) > 0:
            prefix = STYLE_TAG.sub('', translate_input.unicode.partition(p.placeholder)[0])
            label = glyphs.strip()
            if re.fullmatch(r'\d+(?:[,\u2013-]\d+)*', label) and re.search(r'\bet\s+al\.\s*[,;:]?\s*$', prefix, re.I):
                kinds[p.placeholder] = 'author-citation'
                continue
            single_after_sentence = re.fullmatch(r'\d+', label) and re.search(
                r'(?:[A-Za-z]{2,}\d*|\bv\d+(?:\.\d+)+)\.$', prefix, re.I)
            if re.fullmatch(r'\d+(?:,\d+)+', label) or single_after_sentence:
                kinds[p.placeholder] = 'citation'
                continue
        # A fractional continuation must start with a digit immediately after
        # the point. Space or a letter starts a new token, not a decimal tail.
        if re.match(r'\d', glyphs):
            kinds[p.placeholder] = 'decimal'
    return kinds


_ELEMENT = ('(?:A[cglmrstu]|B[aeihkr]?|C[adeflmnorsu]?|D[bsy]|E[rsu]|F[elmr]?|G[ade]|H[efgos]?|I[nr]?|Kr?|L[airuv]|M[dgnot]'
            '|N[abdeiop]?|Os?|P[abdmortu]?|R[abefghnu]|S[bcegimnr]?|T[abcehilm]|U|V|W|Xe|Yb?|Z[nr])')
_ELEMENT_TAIL = re.compile(r'(?<![A-Za-z])(' + _ELEMENT + r'+)$')
# 这些也是英文单词或缩写，单独出现时不能当成元素符号。
_NOT_ELEMENT = {'In', 'As', 'At', 'No', 'He', 'Be', 'Os'}


def _glued_symbol(prefix):
    """紧贴在公式前的元素符号，如 Mn 与下标 3；没有则返回空。"""
    m = _ELEMENT_TAIL.search(STYLE_TAG.sub('', prefix))
    return m[1] if m and re.search('[a-z]', m[1]) and m[1] not in _NOT_ELEMENT else ''


def _lost_glued_text(translate_input, output, placeholders):
    """公式两侧属于同一个记号的文字必须跟着公式走，否则 Mn3X 会只剩 3X。"""
    source, target = (STYLE_TAG.sub('', s) for s in (translate_input.unicode, output))
    for p in placeholders:
        before, _, after = source.partition(p.placeholder)
        moved = target.partition(p.placeholder)
        if (symbol := _glued_symbol(before)) and _glued_symbol(moved[0]) != symbol:
            return symbol
        glyphs = ''.join(c.char_unicode or '' for c in p.formula.pdf_character) if p.formula else ''
        # 左括号在公式里、缩写在正文里：缩写一丢就只剩半个括号。
        acronym = re.match(r'\s*([A-Z]{2,})\s*\)', after) if glyphs.rstrip().endswith('(') else None
        if acronym and not re.match(r'\s*[^（）()]{0,12}' + acronym[1], moved[2]):
            return acronym[1]
    return ''


def _order_key(translate_input):
    """公式换位许可的缓存键：绑定原文和每个公式的字形，换一段或换一个公式都不通用。"""
    glyphs = [(p.placeholder, ''.join(c.char_unicode or '' for c in p.formula.pdf_character))
              for p in translate_input.placeholders if getattr(p, 'formula', None)]
    raw = json.dumps([translate_input.unicode, glyphs], ensure_ascii=False)
    return 'formula-order-v1:' + hashlib.sha256(raw.encode('utf-8')).hexdigest()


def order_approved(translate_input, output, store):
    """整句翻译已逐句核对过的公式顺序可以与原文不同；其他来源仍须同序。"""
    saved = store.get(_order_key(translate_input)) if store is not None and isinstance(output, str) else None
    return bool(saved) and json.loads(saved) == re.findall(r"\{[vV]\d+\}", output)


def check_formula_tokens(translate_input, output, *, reordered=False):
    return not _formula_boundary_problem(translate_input, output, reordered=reordered)


def _split_equation(translate_input, output, placeholders):
    """原文紧挨着的两段公式本是一个等式（K = | −B sin φ），译文不能在中间插字。"""
    glyphs = {p.placeholder: [c.char_unicode or '' for c in p.formula.pdf_character if (c.char_unicode or '').strip()]
              for p in placeholders if getattr(p, 'formula', None)}
    source, text = STYLE_TAG.sub('', translate_input.unicode), STYLE_TAG.sub('', output)
    for first, left in glyphs.items():
        follow = re.match(r'\s*(\{[vV]\d+\})', source.partition(first)[2])
        right = glyphs.get(follow[1]) if follow else None
        if not left or not right:
            continue
        # 两边都是完整的量（x̂ 与 (y=0)）时可以分开；一边停在运算符上就不行。
        whole = (left[-1].isalnum() or left[-1] in ')]}') and (right[0].isalnum() or right[0] in '([{')
        if not whole and first in text and not re.match(r'\s*'+re.escape(follow[1]), text.partition(first)[2]):
            return True
    return False


def _speed_as_direction(output, placeholders):
    """“沿 ~1000 km/s 运动”：速率不是方向。"""
    for p in placeholders:
        glyphs = ''.join(c.char_unicode or '' for c in p.formula.pdf_character) if getattr(p, 'formula', None) else ''
        # 有的字体把斜杠编码成等号。
        if re.search(r'\d\s*[kcm]?m\s*[/=]\s*s\s*$', glyphs) and re.search(
                r'沿着?\s*$', STYLE_TAG.sub('', output).partition(p.placeholder)[0]):
            return True
    return False


def _stranded_modifier(translate_input, output, placeholders):
    """“∼ a single event”的约等号修饰后面的词，译文不能写成“∼，单次事件”。

    有的字体没有文字编码，只能认出“单个无名符号 + a/an + 单词”。
    """
    source, text = STYLE_TAG.sub('', translate_input.unicode), STYLE_TAG.sub('', output)
    for p in placeholders:
        glyphs = [c.char_unicode or '' for c in p.formula.pdf_character if (c.char_unicode or '').strip()] if getattr(p, 'formula', None) else []
        if (len(glyphs) == 1 and (glyphs[0] in '~∼≈' or glyphs[0].startswith('(cid:'))
                and re.match(r'\s*an?\s+[A-Za-z]{3,}', source.partition(p.placeholder)[2])
                and re.match(r'\s*(?:[，。；：、,;:]|$)', text.partition(p.placeholder)[2])):
            return True
    return False


def _formula_boundary_problem(translate_input, output, *, reordered=False):
    from babeldoc.format.pdf.document_il.midend.il_translator import FormulaPlaceholder
    placeholders = [p for p in translate_input.placeholders if isinstance(p, FormulaPlaceholder)]
    tokens = [p.placeholder for p in placeholders]
    if not tokens:
        return ''
    if any(_starts_identifier(output.partition(t)[2]) for t in _enzyme_prefixes(translate_input)):
        return '构型前缀后误接了编号而非酶名'
    if (re.search(r'[\u3400-\u9fff]',output) and _split_crystal_head(translate_input.unicode.partition(tokens[0])[0])
            and not _has_crystal_head(output)):
        return '跨公式重组后遗漏了晶体结构主语'
    pattern = re.compile("|".join(re.escape(t) for t in sorted(tokens, key=len, reverse=True)))
    unknown = set(re.findall(r"\{[vV]\d+\}", output)) - set(re.findall(r"\{[vV]\d+\}", translate_input.unicode))
    before, after = pattern.findall(translate_input.unicode), pattern.findall(output)
    if unknown or (sorted(before) != sorted(after) if reordered else before != after):
        return '重组后的公式标记丢失、增加或顺序变化'
    if lost := _lost_glued_text(translate_input, output, placeholders):
        return f'与公式相连的 {lost} 丢失或分离'
    if _split_equation(translate_input, output, placeholders):
        return '相邻的两个公式标记是同一个等式的两半，中间不能插入文字'
    if _speed_as_direction(output, placeholders):
        return '公式是速率而不是方向，应译为“以……的速率”，不能用“沿”'
    if _stranded_modifier(translate_input, output, placeholders):
        return '公式标记是“约”一类的符号，修饰后面的词，后面不能直接接标点'
    for slot, tail in _percentage_continuations(translate_input):
        if not output.partition(slot)[2].startswith(tail):
            return '公式末尾整数与后续百分数的小数部分不匹配'
    kinds = _formula_boundaries(translate_input, placeholders)
    plain = STYLE_TAG.sub('', output)
    for token, kind in kinds.items():
        if kind == 'author-citation':
            before, _, after = plain.partition(token)
            if re.search(r'[将把取加用]\s*$', before) and re.match(r'\s*\d', after):
                return '重组后引文上标错位'
    # Compare only the source-derived number and citation links. Strip style
    # tags here so that a closing tag cannot hide an adjacent decimal point.
    def boundary_values(text):
        text = STYLE_TAG.sub('', text)
        edges = []
        previous_end = 0
        for m in pattern.finditer(text):
            kind = kinds.get(m[0])
            if kind in {'citation', 'author-citation'}:
                # Citation placement is sentence-level. Chinese may move the
                # identifier within this fragment, but not across its citation.
                edges.append((m[0],prose_numbers(text[previous_end:m.start()])))
            elif kind in {'decimal', 'unknown'}:
                prefix = _DECIMAL_PREFIX.search(text, previous_end, m.start())
                edges.append((m[0], prefix[0] if prefix else None))
            previous_end = m.end()
        return edges
    # 按公式标记对应比较，公式换位后也不会错配。
    result = dict(boundary_values(output))
    for token, expected in boundary_values(translate_input.unicode):
        if expected != result.get(token):
            return ('重组后引文上标前的数值边界改变' if kinds[token] in {'citation', 'author-citation'}
                    else '重组后跨公式的小数边界改变')
    return ''


def _plain_heading(source):
    """“2. Skew-scattering mechanism 1223”：带编号的普通词组。人名、物种名、缩写和符号不算。"""
    match = re.fullmatch(r'\s*(?:\d{1,2}(?:\.\d{1,2})*|[A-Za-z]|[IVXLC]+)[.)]\s+(.+?)[\s.·…]*\d{0,5}\s*', source)
    if not match or not re.fullmatch(r'[A-Za-z][a-z]+(?:[ -][a-z]+)+', match[1]):
        return False
    words = re.split('[ -]', match[1])
    # “Arabidopsis thaliana”这类学名也是首字母大写加小写，靠普通名词的词尾区分。
    return (sum(len(word) >= 5 for word in words) >= 2
            and any(re.search(r'(?:tion|sion|ing|ment|ity|ism|ics|ance|ence|ory|ure|effect|model|method|result)s?$', word) for word in words))


_LONE_CONNECTIVES = {'and': '以及', 'or': '或', 'with': '其中', 'where': '其中'}


def translate_lone_connectives(page, target):
    """两个独立公式之间单独成行的 and、with 等：太短，引擎不送翻译，直接换成固定译法。"""
    from babeldoc.format.pdf.document_il import PdfParagraphComposition as Part, PdfSameStyleUnicodeCharacters
    count = 0
    for paragraph in page.pdf_paragraph if target == 'zh-Hans' else ():
        parts = paragraph.pdf_paragraph_composition
        if paragraph.vertical or not parts or any(p.pdf_formula or p.pdf_same_style_unicode_characters for p in parts):
            continue
        text = _LONE_CONNECTIVES.get(''.join(c.char_unicode or '' for p in parts for c in composition_chars(p)).strip())
        if text:
            paragraph.pdf_paragraph_composition = [Part(pdf_same_style_unicode_characters=PdfSameStyleUnicodeCharacters(
                unicode=text, pdf_style=paragraph.pdf_style))]
            paragraph.unicode = text
            # 英文 and 的框放不下两个汉字，会折成上下两行；右边空着时放宽到够用。
            box, size = paragraph.box, getattr(paragraph.pdf_style, 'font_size', None) or 0
            right = max(box.x2, box.x + (len(text) + .3) * size)
            if not any(q is not paragraph and q.box and q.box.x < right and q.box.x2 > box.x2
                       and q.box.y < box.y2 and q.box.y2 > box.y for q in page.pdf_paragraph):
                box.x2 = right
            count += 1
    return count


def missing_body_translation(source, output, target):
    """Reject a complete unconverted English sentence, not names or scientific labels."""
    if target not in ('zh-Hans','zh-Hant') or not isinstance(output,str):
        return False
    def visible(value):
        return re.sub(STYLE+r'|\{[vV]\d+\}', ' ', value)
    grammar = {'is','are','was','were','has','have','had','can','could','may','showed','suggest','found','used'}
    def prose(s):
        words=re.findall(r'[a-z]+',s.lower())
        return (len(words)>=8 and bool(grammar.intersection(words)) and
                bool({'the','a','an','of','in','that','for','with','this','we'}.intersection(words)))
    source,output=visible(source),visible(output)
    if not re.search(r'[\u3400-\u9fff]',output):
        return prose(source) or _plain_heading(source)
    # Chinese in a neighbouring sentence or on the other side of an anchor
    # is not evidence that this complete source sentence was translated.
    normalize=lambda s: ' '.join(s.casefold().split())
    result=normalize(output)
    return any(prose(s) and normalize(s) in result for s in re.split(r'(?<=[.!?])\s+',source))


def _formula_quantities(value):
    from linguafloat.document_context import scientific_quantities
    return scientific_quantities(re.sub(r'(?<![A-Za-z0-9_])pH(?=[+−-]?\d)', 'pH ', value))


def _numeric_difference(source, text, problem):
    compare = {'片段正文数值发生变化': prose_numbers, '片段小数、百分比或数量级发生变化': _formula_quantities}.get(problem)
    if not compare:
        return ''
    before, after = compare(source), compare(text)
    def display(counts):
        def number(v):
            # Keep large exponents compact. Do not round via Decimal.normalize().
            s=str(v)
            return s.rstrip('0').rstrip('.') if '.' in s and 'E' not in s else s
        return ', '.join(f'{number(v)[:40]}{"%" if pct else ""}×{n}' for (v,pct),n in list(counts.items())[:6]) or '无'
    return f'原文有、候选缺：{display(before-after)}；候选多出：{display(after-before)}'


_REPAIR_NUMBER = re.compile(r'\[\[Q(\d+)\]\]')


def _lock_repair_numbers(source):
    values = []

    def replace(match):
        if match[0].startswith('<'):
            return match[0]
        index = len(values)
        values.append(match[0])
        return f'[[Q{index}]]'

    return re.sub(STYLE+r'|(?:(?<![A-Za-z0-9.])[-+\u2212])?'
                  r'(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][-+\u2212]?\d+)?(?:\s*[%\uff05])?',
                  replace, source), values


def _restore_repair_numbers(text, values):
    if not isinstance(text, str) or _REPAIR_NUMBER.findall(text) != [str(i) for i in range(len(values))]:
        return None
    result = _REPAIR_NUMBER.sub(lambda match: values[int(match[1])], text)
    return None if '[[Q' in result else result


_ELLIPSIS = re.compile(r'(?:[…⋯]\s*)+|\.(?:\s?\.){2,}|。{3,}|[·⋅](?:\s?[·⋅]){2,}')


def added_ellipsis(source, output):
    """译文多出原文没有的省略号，说明模型拿它代替了没译出的内容。"""
    if not isinstance(output, str):
        return False
    count = lambda s: len(_ELLIPSIS.findall(STYLE_TAG.sub('', s)))
    return count(output) > count(source)


def _formula_fragment_problem(source, text, tokens):
    if not isinstance(text, str):
        return "片段译文不是文字"
    if not text.strip():
        return "片段返回空译文"
    if any(token in text for token in tokens) or re.search(r"\{[vV]\d+\}", text):
        return "片段夹带公式标记"
    from linguafloat.document_richtext import style_structure_matches
    if not style_structure_matches(source, text, fragments=True):
        return "片段格式标签丢失、增加或嵌套关系变化"
    if added_ellipsis(source, text):
        return "片段用省略号代替了未译内容"
    from linguafloat.document_terms import term_problem
    if problem := term_problem(source, text):
        return problem
    problem, _ = assess_quantities(source, text)
    if problem:
        return problem
    if missing_plural_identifiers(source,text):
        return "片段中的科学缩写缺失"
    if lost_elevated_comparison(source,text):
        return "比较分句中显著升高的限定或方向缺失"
    # A following immutable slot may carry the closing parenthesis. Text
    # moved after the open acronym would then be read *inside* that name.
    suffix=re.search(r'[（(]\s*([A-Z]{2,}(?:[-/][A-Z0-9]+)*)\s*$',STYLE_TAG.sub('',source))
    if suffix and not re.search(r'[（(]\s*'+re.escape(suffix[1])+r'\s*$',STYLE_TAG.sub('',text)):
        return "片段末尾括号内的科学缩写错位"
    return ""


def bind_phase_adjective(ti, output):
    if not isinstance(output,str):return output
    src=STYLE_TAG.sub('',ti.unicode)
    for ph in ti.placeholders:
        formula=getattr(ph,'formula',None)
        if not formula:continue
        glyph=''.join(c.char_unicode or '' for c in formula.pdf_character).strip()
        if not re.fullmatch('[α-ω][-‐‑−]',glyph):continue
        token=re.escape(ph.placeholder)
        name=re.search(token+r'\s*((?:[A-Z][a-z]?){1,6})[-‐‑]based\b',src)
        if name:
            output=re.sub('('+token+r'(?:'+STYLE+r')*\s*)基于\s*(?='+re.escape(name[1])+r'(?![A-Za-z]))',r'基于\1',output)
    return output


def lost_elevated_comparison(source, output):
    # The first statistical result must not borrow the qualifier of a later comparison.
    plain=lambda s: STYLE_TAG.sub('', s)
    first=re.split(r'\b(?:and (?:demonstrated|showed)|although)\b|[.;](?!\d)',plain(source),maxsplit=1,flags=re.I)[0]
    if not re.match(r'\s*Compared (?:with|to)\b',first,re.I) or not re.search(r'\bsignificantly (?:elevated|increased|higher)\b',first,re.I) or not re.search(r'[\u3400-\u9fff]',output):return False
    clause=re.split(r'[。；]|[，,]\s*(?:且|并且|并|而且)(?=[^。；]{0,30}(?:相比|高于|比较|相较))',plain(output),maxsplit=1)[0]
    return not (re.search(r'显著|明显|统计学',clause) and re.search(r'高|升|增',clause))


def plural_identifiers(source):
    return sorted(set(re.findall(r'(?<![A-Za-z0-9])([A-Z]{2,})s(?![A-Za-z0-9])',source)))


def missing_plural_identifiers(source, output):
    # Plural scientific abbreviations can also be rendered in singular form
    # in Chinese. Do not confuse plural -s with lowercase letters in a name.
    terms = plural_identifiers(source)
    return any(not re.search(r'(?<![A-Za-z0-9])'+term+r's?(?![A-Za-z0-9])',output) for term in terms)


def _formula_reply(response, fragments):
    try:
        data = json.loads(response)
    except (ValueError, TypeError) as exc:
        raise ValueError("补译响应不是有效 JSON") from exc
    expected = {item["id"] for item in fragments}
    if not isinstance(data, list) or len(data) != len(expected):
        raise ValueError("片段数量不匹配")
    values = {}
    for item in data:
        if (not isinstance(item, dict) or type(item.get("id")) is not int
                or item["id"] not in expected or item["id"] in values):
            raise ValueError("片段编号缺失、重复或不匹配")
        values[item["id"]] = item.get("output")
    return values


def _repair_request(translator, messages, *, budget, part):
    from linguafloat.document_core import DocumentError, DocumentRequestError, recoverable_transport
    try:
        return translator.request(messages, budget=budget, part=part, recover_transport=True)
    except DocumentRequestError as exc:
        if recoverable_transport(exc):
            raise DocumentError(f"[公式旁文字补译失败] {part} 请求超时或连接断开，已保留该段原文") from None
        raise


def _translate_label_sentences(ti, translator, budget):
    """Translate prose around short inline labels without cutting through its clauses."""
    if getattr(getattr(translator,'job',None),'target',None) not in ('zh-Hans','zh-Hant') or '<' in ti.unicode:
        return None
    tags={}; raw=ti.unicode
    for i,p in enumerate(ti.placeholders,1):
        formula=getattr(p,'formula',None)
        if not formula or raw.count(p.placeholder)!=1: return None
        label=''.join(c.char_unicode or '' for c in formula.pdf_character).strip()
        if not re.fullmatch(r'[A-Za-z0-9α-ωΑ-Ω+−,./%-]{1,16}',label):return None
        tags[p.placeholder]=f'<k{i}>{label}</k{i}>'
    if len(tags)<3 or not re.search(r'\{[vV]\d+\}\s*[A-Za-z]{1,8}\s*\{[vV]\d+\}',raw):return None
    sentences=re.split(r'(?<=[.!?])\s+(?=(?:[A-Z][a-z]+\d+|The|This|These|Those|It|We|They|Its|In|A|An|However|Thus|Removing|Significantly)\b)',raw)
    slots=re.compile(r'\{[vV]\d+\}')
    def mark(s):
        return re.sub(r'\{[vV]\d+\}',lambda m:tags.get(m[0],m[0]),s)
    packet=[dict(id=i,input=mark(s),slots=[tags[t] for t in slots.findall(s)]) for i,s in enumerate(sentences)]
    msgs=translator.messages('');msgs[0]['content']+=(
        ' Translate WHOLE sentences into faithful Chinese; all predicates, objects, qualifications and identifiers must survive. '
        'Return a JSON array of {id,output}, where output is an ARRAY of Chinese strings. '
        'The page already supplies every scientific label in the listed slots, in that fixed order. '
        'Write the prose before, between and after them. With n slots return exactly n+1 strings (empty is OK); '
        'with no slots return one complete translation. Never output tags or reproduce a slot in your strings. '
        'Compose the whole sentence together, not each gap independently. Rephrase using a following clause when '
        'needed to keep the fixed labels attached to the correct scientific entities. Never shorten to fit.')
    msgs[1]['content']=json.dumps(dict(sentences=packet),ensure_ascii=False)
    # A miss on this optional route is not a failed paragraph. Only enter
    # the guarded request path for a cache hit or an online translation.
    if translator.job.relayout_only and translator.store.get(translator.cache_key(msgs)) is None:
        return None
    reply=_repair_request(translator,msgs,budget=budget,part='完整句内科学标识补译')
    try:
        values=_formula_reply(reply,packet);out=[]
        for i,s in enumerate(sentences):
            gaps=values[i]; anchors=slots.findall(s)
            if not isinstance(gaps,list) or len(gaps)!=len(anchors)+1 or not all(isinstance(g,str) for g in gaps):raise ValueError
            prose=' '.join(gaps)
            if not re.search(r'[\u3400-\u9fff]',prose) or slots.search(prose) or re.search(r'</?[A-Za-z][^>]*>',prose):raise ValueError
            v=gaps[0]+''.join(t+g for t,g in zip(anchors,gaps[1:]))
            strip=lambda q:slots.sub(' ',q)
            if _formula_fragment_problem(strip(s),prose,[]):raise ValueError
            ids=r'(?<![a-zA-Z0-9])[a-zA-Z]{2,}\d+[a-zA-Z0-9]*'
            if sorted(re.findall(ids,strip(v)))!=sorted(re.findall(ids,strip(s))):raise ValueError
            out.append(v.strip())
        result=''.join(out)
        if not check_formula_tokens(ti,result):raise ValueError
        return result
    except ValueError:
        if getattr(translator,'store',None) is not None:translator.store.discard(translator.cache_key(msgs))
        return None


_SENTENCE_END = re.compile(r'(?<=[.!?])\s+(?=[A-Z])')
_ABBREVIATION = re.compile(r'(?:\b(?:Figs?|Eqs?|Refs?|Secs?|Tabs?|Nos?|Dr|Prof|vs|cf|al|e\.g|i\.e|approx|resp)|\b[A-Z])\.$', re.I)
_SLOT = re.compile(r'\{[vV]\d+\}')


def _slot_sentences(raw):
    """按句切分；缩写后不切，也不从格式标签中间切开。"""
    parts, start = [], 0
    for m in _SENTENCE_END.finditer(raw):
        piece = raw[start:m.start()]
        plain = STYLE_TAG.sub('', piece)
        opened = len(re.findall(r'<(?!/)[^<>]*>', piece)) - piece.count('</')
        if opened or _ABBREVIATION.search(plain):
            continue
        parts.append(piece)
        start = m.end()
    parts.append(raw[start:])
    return [p for p in parts if p.strip()]


_SLOT_TAG = re.compile(r'<k(\d+)>[^<>]*</k\1>|<k(\d+)\s*/>')


def _slot_sentence_text(output, tokens):
    """把译文里的 <kN/> 换回公式标记；格式不对时原样留下，交给校验拒绝。"""
    if not isinstance(output, str):
        return None
    return _SLOT_TAG.sub(lambda m: tokens.get(int(m[1] or m[2]), m[0]), output)


def _slot_sentence_problem(source, text):
    """核对一整句：公式一个不多、一个不少，位置可随中文语序调整。"""
    if not isinstance(text, str):
        return '整句译文不是文字'
    if re.search(r'</?k\d+', text) or sorted(_SLOT.findall(text)) != sorted(_SLOT.findall(source)):
        return '整句译文的公式标记缺失、重复或增加'
    before, prose = _SLOT.sub(' ', source), _SLOT.sub(' ', text)
    if not re.search(r'[\u3400-\u9fff]', prose):
        return '整句未译成中文'
    if problem := _formula_fragment_problem(before, prose, _SLOT.findall(source)):
        return problem
    # 一句话只剩虚词时，数值和标签检查都看不出谓语已经丢了。
    words = re.findall(r'\b[a-z]{2,}\b', STYLE_TAG.sub('', before))
    if len(words) >= 3 and len(re.findall(r'[\u3400-\u9fff]', prose))*2 < len(words):
        return '整句译文过短，可能漏译谓语'
    ids = r'(?<![a-zA-Z0-9])[a-zA-Z]{2,}\d+[a-zA-Z0-9]*'
    plain = lambda s: sorted(re.findall(ids, STYLE_TAG.sub('', s)))
    if plain(before) != plain(prose):
        return '科学标识缺失或改变'
    return ''


def _translate_slot_sentences(ti, translator, budget):
    """整句翻译，公式随句子一起安放；避免把句子切碎后各译各的。

    公式不要求保持英文顺序：强行同序会把“Γ→0 时按 1/Γ 发散”译反。

    不合格的句子只补一次，再不行就仅把那一句交给逐片段补译。
    """
    job = getattr(translator, 'job', None)
    if getattr(job, 'target', None) not in ('zh-Hans', 'zh-Hant'):
        return None
    from babeldoc.format.pdf.document_il.midend.il_translator import FormulaPlaceholder
    raw, tags, tokens = ti.unicode, {}, {}
    formulas = [p for p in ti.placeholders if isinstance(p, FormulaPlaceholder)]
    for i, p in enumerate(formulas, 1):
        glyphs = ''.join(c.char_unicode or '' for c in p.formula.pdf_character).strip() if p.formula else ''
        if not glyphs or raw.count(p.placeholder) != 1:
            return None
        tags[p.placeholder] = f"<k{i}>{re.sub(r'[<>]', ' ', glyphs)[:80]}</k{i}>"
        tokens[i] = p.placeholder
    if not tags or set(_SLOT.findall(raw)) != set(tags):
        return None
    sentences = _slot_sentences(raw)
    rows = [dict(id=i, input=_SLOT.sub(lambda m: tags[m[0]], s))
            for i, s in enumerate(sentences) if re.search(r'[A-Za-z]{2,}', STYLE_TAG.sub('', _SLOT.sub(' ', s)))]
    if not rows:
        return None
    for row in rows:
        # 缩写检查会拒绝只写中文全称的译文，先在请求里说明，免得白费一次纠错。
        if terms := plural_identifiers(row['input']):
            row['keep'] = terms
    groups, size = [[]], 0
    for row in rows:
        weight = row['input'].count('</k')*100 + len(row['input'])
        if groups[-1] and size+weight > 3000:
            groups.append([])
            size = 0
        groups[-1].append(row)
        size += weight

    def build(packet):
        messages = translator.messages('')
        messages[0]['content'] += (
            ' Sentence-slot translation v2. Translate WHOLE sentences into faithful, natural Chinese. '
            'Return a JSON array of {id,output}, where output is one Chinese string. '
            'Each <kN>...</kN> is a formula already printed on the page; its content only tells you what it is. '
            'Write it as the empty tag <kN/> at the place where it belongs in the Chinese sentence, exactly once each. '
            'Formulas may change order whenever Chinese word order requires it, but every formula must keep '
            'the same grammatical and physical role as in the source: never exchange a condition with a result, '
            'or one variable, sample or citation with another. '
            'Text touching a formula, such as Mn<k3>3X</k3>, is one symbol: keep it attached as Mn<k3/>. '
            'With the formulas in place the string must be a complete and grammatical sentence. '
            'Every predicate, object, negation and qualification must survive. '
            'If the input starts or ends in the middle of a sentence, leave it unfinished there; do not guess a cut word. '
            'Never use an ellipsis to stand for missing words. '
            'Preserve every style tag, number and scientific identifier. A check field is a correction instruction, not text to translate.')
        if any('keep' in row for row in packet):
            messages[0]['content'] += (' The literal abbreviations listed in keep must appear in that output, '
                                       'even when their Chinese names are used.')
        messages[1]['content'] = json.dumps(dict(sentences=packet), ensure_ascii=False)
        return messages

    offline = getattr(job, 'relayout_only', False)
    store = getattr(translator, 'store', None)
    def ask(packet, part):
        messages = build(packet)
        # 仅重新排版时，缺缓存不算段落失败，退回原有路径查旧缓存。
        if offline and (store is None or store.get(translator.cache_key(messages)) is None):
            return None, messages
        reply = _repair_request(translator, messages, budget=budget, part=part)
        try:
            return _formula_reply(reply, packet), messages
        except ValueError:
            return {}, messages

    record = getattr(translator, 'record_fragment_rejection', None)
    done = {}

    def sentence_input(source):
        part = copy.copy(ti)
        part.unicode = source
        anchors = _SLOT.findall(source)
        part.placeholders = [p for p in ti.placeholders if getattr(p, 'placeholder', None) in anchors
                             or getattr(p, 'left_placeholder', None) and p.left_placeholder in source]
        return part

    for n, group in enumerate(groups, 1):
        suffix = f' {n}/{len(groups)}' if len(groups) > 1 else ''
        values, first = ask(group, '公式整句翻译'+suffix)
        if values is None:
            return None
        def check(rows_, values_, stage):
            bad = []
            for row in rows_:
                raw_text = values_.get(row['id'])
                text = _slot_sentence_text(raw_text, tokens)
                source = sentences[row['id']]
                problem = _slot_sentence_problem(source, text)
                if not problem:
                    part = sentence_input(source)
                    text = restore_percentage_continuations(part, text)
                    problem = _formula_boundary_problem(part, text, reordered=True)
                if problem:
                    bad.append((row, problem))
                    if record:
                        record(dict(id=row['id'], input=row['input']), raw_text, raw_text, problem, '', stage, None)
                else:
                    done[row['id']] = text
            return bad
        bad = check(group, values, '整句翻译')
        if not bad:
            continue
        if store is not None and not offline:
            store.discard(translator.cache_key(first))
        if not offline:
            values, second = ask([dict(row, check=problem) for row, problem in bad], '公式整句翻译 · 纠错'+suffix)
            bad = check([row for row, _ in bad], values, '整句纠错')
            if bad and store is not None:
                store.discard(translator.cache_key(second))
        try:
            for row, _ in bad:
                part = sentence_input(sentences[row['id']])
                done[row['id']] = translate_formula_segments(part, translator, whole_sentences=False)
        finally:
            # 失败时未完成的句子记为空，下次只补这些句子，不重付整组。
            if store is not None and not offline:
                store.put(translator.cache_key(first), json.dumps(
                    [dict(id=row['id'], output=_SLOT.sub(lambda m: tags[m[0]], done[row['id']])
                          if row['id'] in done else None) for row in group], ensure_ascii=False))
    result = restore_percentage_continuations(ti, ''.join(done.get(i, s).strip() for i, s in enumerate(sentences)))
    if not check_formula_tokens(ti, result, reordered=True):
        return None
    order = _SLOT.findall(result)
    if order != _SLOT.findall(raw):
        if store is None:
            return None
        if not offline:
            store.put(_order_key(ti), json.dumps(order))
    return result


# 同一片段连续失败这么多次后停止，不再原样重发。
MAX_FRAGMENT_ATTEMPTS = 4


def translate_formula_segments(translate_input, translator, *, whole_sentences=True):
    """Reconstruct immutable formulas around translated, explicitly keyed prose."""
    from babeldoc.format.pdf.document_il.midend.il_translator import FormulaPlaceholder
    from linguafloat.document_core import DocumentError, formula_content_repair_limit
    placeholders = [p for p in translate_input.placeholders if isinstance(p, FormulaPlaceholder)]
    tokens = [p.placeholder for p in placeholders]
    pattern = "(" + "|".join(re.escape(t) for t in sorted(tokens, key=len, reverse=True)) + ")" if tokens else None
    pieces = re.split(pattern, translate_input.unicode) if pattern else [translate_input.unicode]
    # Some native formula runs include both the fraction and its unit, or end
    # with the integer part while '.digits' starts the following prose run.
    # Lock both trailing ('8.') and leading ('.113') decimal boundaries out of
    # the model's movable prose so models cannot turn '.' into '。'.
    fixed_tails = {}
    fixed_heads = {}
    fixed_tail_seams = {}
    fixed_head_seams = {}
    boundaries = _formula_boundaries(translate_input, placeholders)
    glyph_map = {
        p.placeholder: ''.join(c.char_unicode or '' for c in p.formula.pdf_character) if p.formula else ''
        for p in placeholders
    }
    for i in range(1, len(pieces), 2):
        if boundaries.get(pieces[i]) in {'decimal', 'unknown'}:
            head_part, tail_part, seam_tags = _split_decimal_prefix(pieces[i - 1], return_open=True)
            if tail_part:
                fixed_tails[i - 1] = tail_part
                if seam_tags:
                    fixed_tail_seams[i - 1] = seam_tags
                pieces[i - 1] = head_part
        if i + 1 < len(pieces) and glyph_map.get(pieces[i], '').rstrip()[-1:].isdigit():
            lead_part, rest_part, seam_tags = _split_decimal_head(pieces[i + 1], return_open=True)
            if lead_part:
                fixed_heads[i + 1] = lead_part
                if seam_tags:
                    fixed_head_seams[i + 1] = seam_tags
                pieces[i + 1] = rest_part
    fragments = [dict(id=i, input=text) for i, text in enumerate(pieces)
                 if i % 2 == 0 and re.search(r"[A-Za-z]{2,}|[\u3400-\u9fff]", STYLE_TAG.sub('', text))]
    if not fragments:
        return translate_input.unicode
    budget = [max(0, min(3, int(getattr(translator, "retries", 0))))]
    complete = _translate_slot_sentences(translate_input, translator, budget) if whole_sentences else None
    if complete is None:
        complete = _translate_label_sentences(translate_input, translator, budget)
    if complete is not None:
        return complete
    messages = translator.messages("")
    messages[0]["content"] += (
        " Formula-segment repair v2. Return a JSON array of {id, output} objects, one for every fragment."
        " Translate each fragment independently using the context only to resolve meaning."
        " Never move words between fragments. Do not output any formula placeholders."
        " Preserve all style tags exactly, including their nesting and scope; never merge or remove spans."
        " Preserve numbers exactly, including a trailing decimal point next to a protected formula."
        " Fragments may begin or end with incomplete sentences."
        " Leave an incomplete fragment incomplete; never add an ellipsis for the missing part."
        " Do not translate or output context. Do not add explanations or Markdown fences.")
    messages[1]["content"] = json.dumps(dict(fragments=fragments, context=translate_input.unicode), ensure_ascii=False)
    constraints=[]
    for item in fragments:
        terms=plural_identifiers(item['input'])
        if terms: constraints.append(f"Fragment {item['id']}: retain the literal abbreviations {', '.join(terms)} even when expanding their names.")
        counts=prose_numbers(item['input'])
        if any(percent for _,percent in counts) or sum(counts.values())>=4:
            expected=', '.join(f'{n}{"%" if pct else ""} ({count}x)' for (n,pct),count in counts.items())
            constraints.append(f"Fragment {item['id']}: check numeric values and occurrence counts: {expected}. Keep digits, signs and percentages within the same statement; do not translate numerals into words or copy this checklist.")
        if re.search(r'\bsignificantly (?:elevated|increased|higher)\b',item['input'],re.I):
            constraints.append(f"Fragment {item['id']}: explicitly translate the direction and significance for each comparator; do not move either to a later clause.")
    if constraints: messages[0]['content']+=' '+' '.join(constraints)
    import time
    # Both allowances are per paragraph, never replenished for each fragment.
    content_left = formula_content_repair_limit(getattr(translator, 'content_repairs', None))
    repair_deadline = time.monotonic() + max(0.01, float(getattr(translator, 'formula_repair_deadline', 300.0)))
    store = getattr(translator, "store", None)
    control = getattr(translator, "control", None)
    recovered = False
    partial_key=None
    if store is not None:
        signature=[(p.placeholder,''.join(c.char_unicode or '' for c in p.formula.pdf_character) if p.formula else '') for p in placeholders]
        partial_key='formula-partial-v1:'+translator.cache_key(messages)+':'+json.dumps(signature,ensure_ascii=False)
    saved=store.get(partial_key) if partial_key else None
    accepted={}

    def checkpoint():
        if control is not None:
            control.checkpoint()

    def discard(request):
        if store is not None:
            store.discard(translator.cache_key(request))

    def rejected_fragment(item, candidate, compared, problem, stage, sent_fragment=None):
        record = getattr(translator, 'record_fragment_rejection', None)
        if record:
            difference = _numeric_difference(item['input'], compared, problem) if isinstance(compared,str) else ''
            record(item, candidate, compared, problem, difference, stage, sent_fragment)

    evidence = ''
    def stop(reason):
        location = getattr(translator, "location", "文档")
        error = DocumentError(f"[公式旁文字补译失败] {location}：{reason}。未改动原公式，未发布不完整译文。"
                            "已有合格译文缓存保留。")
        error.fragment_evidence = evidence
        raise error

    def reserve(reason):
        nonlocal recovered, content_left
        checkpoint()
        if getattr(getattr(translator, "job", None), "relayout_only", False):
            stop(reason + "；仅重新排版不会发送补译请求")
        if time.monotonic() >= repair_deadline:
            if partial_key and accepted:
                store.put(partial_key,json.dumps(accepted,ensure_ascii=False))
                reason+=f'；已单独保留 {len(accepted)} 个通过片段，未把整段标为通过'
            stop(reason + "；单段补译耗时已达上限")
        if content_left <= 0:
            if partial_key and accepted:
                store.put(partial_key,json.dumps(accepted,ensure_ascii=False))
                reason+=f'；已单独保留 {len(accepted)} 个通过片段，未把整段标为通过'
            stop(reason + "；内容纠错额度已用尽")
        content_left -= 1
        recovered = True

    def _chunk_messages(chunk_items):
        if len(chunk_items) == len(fragments):
            return messages
        chunk_msgs = copy.deepcopy(messages)
        chunk_msgs[1]["content"] = json.dumps(
            dict(fragments=chunk_items, context=translate_input.unicode[:4000]), ensure_ascii=False
        )
        return chunk_msgs

    def _request_chunk(chunk_items, part_label):
        chunk_msgs = _chunk_messages(chunk_items)
        failures = 0
        while True:
            if time.monotonic() >= repair_deadline:
                if partial_key and accepted:
                    store.put(partial_key, json.dumps(accepted, ensure_ascii=False))
                stop(f"{part_label}；单段补译耗时已达上限")
            try:
                response = _repair_request(translator, chunk_msgs, budget=budget, part=part_label)
            except DocumentError as exc:
                if len(chunk_items) > 1 and "请求超时或连接断开" in str(exc):
                    mid = len(chunk_items) // 2
                    left = _request_chunk(chunk_items[:mid], f"{part_label}·前半")
                    right = _request_chunk(chunk_items[mid:], f"{part_label}·后半")
                    return {**left, **right}
                raise
            checkpoint()
            try:
                return _formula_reply(response, chunk_items)
            except ValueError as exc:
                discard(chunk_msgs)
                failures += 1
                if failures >= MAX_FRAGMENT_ATTEMPTS:
                    stop(f"{exc}；连续 {failures} 次返回格式不合格，已停止重试")
                reserve(str(exc))

    previous={}
    if saved:
        try:previous={int(k):v for k,v in json.loads(saved).items() if isinstance(v,str)}
        except (ValueError,AttributeError,TypeError):store.discard(partial_key)
    if not previous:
        if len(fragments) > 6:
            chunks = []
            cur, cur_len = [], 0
            for it in fragments:
                it_len = len(it['input'])
                if cur and (len(cur) >= 5 or cur_len + it_len > 500):
                    chunks.append(cur)
                    cur, cur_len = [], 0
                cur.append(it)
                cur_len += it_len
            if cur:
                chunks.append(cur)
            values = {}
            for ci, ch in enumerate(chunks, 1):
                values.update(_request_chunk(ch, f"公式间文字补译·分块 {ci}/{len(chunks)}"))
        else:
            values = _request_chunk(fragments, "公式间文字补译")
    if previous:
        values={f['id']:previous.get(f['id']) for f in fragments}
        recovered=True

    anchors = _enzyme_prefixes(translate_input)
    split_head = (len(pieces)>2 and _split_crystal_head(pieces[0]) and
                  getattr(getattr(translator,'job',None),'target',None) in ('zh-Hans','zh-Hant'))
    def problem_for(item, value):
        reason = _formula_fragment_problem(item['input'], value, tokens)
        if not reason and missing_body_translation(item['input'],value,getattr(getattr(translator,'job',None),'target',None)):
            reason='正文片段仍为原文'
        index = item['id']
        if not reason and index and pieces[index-1] in anchors and _starts_identifier(value):
            return '构型前缀后误接了编号而非酶名'
        symbol = _glued_symbol(item['input']) if index+1 < len(pieces) else ''
        if not reason and symbol and _glued_symbol(value) != symbol:
            return f'片段末尾与公式相连的 {symbol} 丢失或分离'
        if (not reason and split_head and index==2 and isinstance(values.get(0),str)
                and not _has_crystal_head(values[0]+value)):
            return '跨公式重组后遗漏了晶体结构主语'
        return reason
    problems = {item["id"]: problem_for(item, values[item["id"]])
                for item in fragments}
    if any(problems.values()):
        if not previous:  # A missing entry in a partial cache is not a model reply.
            for item in fragments:
                i=item['id']
                if problems[i]:
                    rejected_fragment(item, values[i], values[i], problems[i], '初次片段')
        discard(messages)
    rejected = [item for item in fragments if problems[item['id']]]
    accepted.update({i:v for i,v in values.items() if not problems[i]})
    if rejected and partial_key and accepted and not getattr(getattr(translator,'job',None),'relayout_only',False):
        store.put(partial_key,json.dumps(accepted,ensure_ascii=False))
    if len(rejected)>1 and content_left and not getattr(getattr(translator,'job',None),'relayout_only',False):
        packet=[]
        for item in rejected:
            i=item['id']; why=problems[i]
            rule=_numeric_difference(item['input'],values[i],why) or why
            if i and pieces[i-1] in anchors:
                rule+='；前置 '+anchors[pieces[i-1]]+' 修饰酶名，勿接编号。'
            if split_head and i==2 and not _has_crystal_head(values[0] if isinstance(values.get(0),str) else ''):
                rule+='；该实体的晶体结构是主语，应在实体名后译出。'
            packet.append(dict(item,check=rule))
        group=translator.messages('')
        group[0]['content']+=(' Correct ONLY the listed fragments. Return one JSON array of {id,output}; '
            'do not alter IDs. Keep scientific values, grammatical relations, style and all descriptive clauses. '
            'Do not copy placeholders. Context is read-only. The check field is a correction instruction, not text to translate.')
        group[1]['content']=json.dumps(dict(fragments=packet,context=translate_input.unicode[:6000]),ensure_ascii=False)
        reserve('不合格片段定向纠错')
        response=_repair_request(translator,group,budget=budget,part='公式间文字补译 · 不合格片段组')
        checkpoint()
        try:
            replacements=_formula_reply(response,rejected)
        except ValueError:
            discard(group)  # Never guess how malformed IDs map back to the paragraph.
        else:
            values.update(replacements)
            problems.update((item['id'],problem_for(item,values[item['id']])) for item in rejected)
            for item in rejected:
                i=item['id']
                if problems[i]:
                    rejected_fragment(item, replacements[i], replacements[i], problems[i], '分组纠错')
            accepted.update({i:v for i,v in replacements.items() if not problems[i]})
            if any(problems.values()): discard(group)
    for item in fragments:
        identity, source = item["id"], item["input"]
        problem = problems[identity]
        if not problem:
            continue
        # Only the rejected prose is requested again; formula slots and the
        # other validated fragments never leave their original positions.
        single = translator.messages("")
        single[0]["content"] += (
            " Formula-segment single repair v3. The user JSON contains fragment and reference-only context."
            " Translate only fragment as plain text, not JSON. Keep its grammatical role and every style tag."
            " Context is not a translation target. Never copy any formula placeholders from context."
            " Do not move, add or omit words to complete the surrounding sentence."
            " Include the measured entity, its abbreviation and quantity even in a passive construction."
            " When the fragment ends with an unclosed parenthesized acronym, leave it at the very end;"
            " put the measured entity before the method. The closing parenthesis belongs to the next slot."
            " Return nonempty translated text without explanations or Markdown fences.")
        single[1]["content"] = json.dumps(dict(fragment=source, context=translate_input.unicode[:6000]), ensure_ascii=False)
        if identity and pieces[identity-1] in anchors:
            single[0]['content'] += (' The preceding immutable prefix '+anchors[pieces[identity-1]]+
                ' modifies the enzyme name at the beginning of this fragment. Begin with that enzyme name, not its identifier. Do not repeat the prefix.')
        if split_head and identity==2 and not _has_crystal_head(values[0] or ''):
            single[0]['content'] += (' Chinese word order places the head noun from the preceding fragment after its modifier. '
                'Keep the crystal structure of the named entity as the subject, not the entity alone. Include 晶体结构 (or 晶體結構) in its first sentence.')
        if constraints: single[0]['content']+=' '+' '.join(c for c in constraints if c.startswith(f'Fragment {identity}:'))
        text = values[identity]
        context_repair_tried = False
        attempts = 0
        while problem:
            diff = _numeric_difference(source, text, problem)
            if diff or not evidence:
                evidence = f'片段 {identity}'+('；'+diff if diff else '')
            if attempts >= MAX_FRAGMENT_ATTEMPTS:
                if partial_key and accepted:
                    store.put(partial_key,json.dumps(accepted,ensure_ascii=False))
                stop(f"片段 {identity}：{problem}；连续 {attempts} 次纠错仍不合格，已停止重试")
            attempts += 1
            reserve(f"片段 {identity}：{problem}")
            request = single
            locked = None
            if diff and context_repair_tried and '[[Q' not in source:
                # Do not repeat the same prompt or expose rejected numbers to the model.
                masked, locked = _lock_repair_numbers(source)
                request = translator.messages('')
                request[0]['content'] += (
                    ' Translate only the isolated_fragment field as plain text, even if it is part of a sentence. '
                    ' Copy each [[Qn]] marker exactly once, in order; it stands for an immutable original number. '
                    ' Never substitute a numeral for a marker and never introduce new numbers. '
                    ' Preserve units, tags, scientific names, and every clause exactly in meaning. '
                    ' The surrounding text is already present. Do not add a list number, heading, or explanation.')
                request[1]['content'] = json.dumps(dict(isolated_fragment=masked), ensure_ascii=False)
            else:
                if diff:
                    single[1]['content'] = json.dumps(dict(fragment=source, context=translate_input.unicode[:6000], numeric_check=diff),ensure_ascii=False)
                elif attempts > 1:
                    # 带上被拒原因，避免把刚失败的提示词原样重发。
                    single[1]['content'] = json.dumps(dict(fragment=source, context=translate_input.unicode[:6000],
                        check=problem, attempt=attempts),ensure_ascii=False)
                context_repair_tried = True
            text = _repair_request(translator, request, budget=budget, part=f"公式间文字补译 · 片段 {identity}")
            returned_text = text
            checkpoint()
            if locked is not None:
                text = _restore_repair_numbers(text, locked)
            problem = ('片段数值标记缺失、重复或顺序变化' if locked is not None and text is None
                       else problem_for(item, text))
            if not problem and text.lstrip().startswith(("```", '[{', '{"')):
                problem = "单片段补译未返回纯文本"
            if problem:
                rejected_fragment(item, returned_text, text, problem,
                                  '数字占位纠错' if locked is not None else '单片段纠错',
                                  masked if locked is not None else None)
                discard(request)
            else:
                values[identity] = text
                accepted[identity] = text
                evidence = ''

    for identity, text in values.items():
        pieces[identity] = text
    def _reassemble_piece(i: int, piece: str) -> str:
        combined = _merge_synthetic_seam(fixed_heads.get(i, ''), piece, fixed_head_seams.get(i, []))
        return _merge_synthetic_seam(combined, fixed_tails.get(i, ''), fixed_tail_seams.get(i, []))

    result = restore_percentage_continuations(
        translate_input,
        ''.join(_reassemble_piece(i, piece) for i, piece in enumerate(pieces)),
    )
    if missing_body_translation(translate_input.unicode, result, getattr(getattr(translator,'job',None),'target',None)):
        discard(messages)
        stop("正文整段未得到目标语言译文")
    if problem := _formula_boundary_problem(translate_input, result):
        discard(messages)
        stop(problem)
    checkpoint()
    if recovered and store is not None:
        if partial_key:store.discard(partial_key)
        store.put(translator.cache_key(messages), json.dumps(
            [dict(id=item["id"], output=values[item["id"]]) for item in fragments], ensure_ascii=False))
    return result


class ScientificLayout:
    def __init__(self, source, translator, warnings):
        import pymupdf as fitz
        self.references = {}
        self.source_words = {}
        self.translator, self.warnings = translator, warnings
        self.prepared = set()
        self.affected = False
        with fitz.open(source) as doc:
            in_refs = False
            for page in doc:
                self.source_words[page.number] = [(w[4], (w[0], page.rect.height-w[3], w[2], page.rect.height-w[1]))
                                                  for w in page.get_text("words")] if not page.rotation and not page.cropbox.x0 and not page.cropbox.y0 else []
                entries = reference_entries(page, in_refs)
                in_refs = bool(entries)
                self.references[page.number] = (page.rect.height, entries)
                self.affected |= bool(entries) or any(re.search(r"mth|math|symbol|cmex|cmsy|advp4c", f[3], re.I)
                                                     for f in page.get_fonts(full=True))

    def prepare(self, docs):
        from babeldoc.format.pdf.document_il import Box, PdfParagraphComposition, PdfSameStyleUnicodeCharacters
        pending = []
        for page in docs.page:
            if id(page) in self.prepared:
                continue
            self.prepared.add(id(page))
            from linguafloat.document_geometry import join_fragmented_paragraphs, attach_formula_rules
            join_fragmented_paragraphs(page, self.source_words.get(page.page_number, []))
            height, entries = self.references.get(page.page_number, (0, []))
            fonts = {f.font_id: f.name or "" for f in page.pdf_font}
            for obj in page.pdf_xobject:
                fonts.update({(obj.xobj_id, f.font_id): f.name or "" for f in obj.pdf_font})
            # Replace only fully assigned source characters. Unassigned content
            # stays in its original paragraph; references never absorb a heading.
            for entry in entries:
                bx = entry["box"]
                mark = entry["marker"]
                target = [mark[0] - .5, height - bx[3] - .5, bx[2] + .5, height - min(mark[1], bx[1]) + .5]
                matched, template = [], None
                for paragraph in page.pdf_paragraph:
                    remaining = []
                    changed = False
                    for part in paragraph.pdf_paragraph_composition:
                        chars = composition_chars(part)
                        picked = [c for c in chars if c.box and target[0] <= (c.box.x+c.box.x2)/2 <= target[2]
                                  and target[1] <= (c.box.y+c.box.y2)/2 <= target[3]]
                        if not picked:
                            remaining.append(part)
                            continue
                        if part.pdf_formula and len(picked) != len(chars):
                            remaining.append(part)
                            continue
                        template = template or paragraph
                        changed = True
                        matched.extend(picked)
                        remaining.extend(PdfParagraphComposition(pdf_character=c) for c in chars if c not in picked)
                    paragraph.pdf_paragraph_composition = remaining
                    if changed:
                        paragraph.unicode = "".join(c.char_unicode or "" for part in remaining for c in composition_chars(part))
                        leftover = [c.box for part in remaining for c in composition_chars(part) if c.box]
                        if leftover:
                            paragraph.box = Box(min(b.x for b in leftover), min(b.y for b in leftover),
                                                max(b.x2 for b in leftover), max(b.y2 for b in leftover))
                if not matched or template is None:
                    continue
                if getattr(getattr(self.translator, 'job', None), 'skip_references', False):
                    # This independent detector can confirm an entry even when
                    # the enclosing bibliography boundary is still uncertain.
                    page.pdf_character.extend(matched)
                    continue
                parts = reference_title(entry["text"])
                text = entry["text"]
                if re.search(r"\b(?:[A-Z][a-z]?\d)|[₀-₉⁰-⁹]|[\x00-\x08\x0e-\x1f]", text):
                    page.pdf_character.extend(matched)
                    self.warnings.append(f"原始第 {page.page_number+1} 页参考文献 {entry['number']}：含化学式或特殊字体，保留整条原始字形和编号。")
                    continue
                if not parts:
                    self.warnings.append(f"原始第 {page.page_number+1} 页参考文献 {entry['number']}：题名边界不明确，保留该条原文及编号。")
                ref = copy.copy(template)
                from collections import Counter
                styles = Counter((c.pdf_style.font_id, c.pdf_style.font_size) for c in matched
                                 if c.pdf_style and (c.char_unicode or "").strip() and c.box.x2 > bx[0]-.5)
                if styles:
                    body_style = styles.most_common(1)[0][0]
                    ref.pdf_style = copy.deepcopy(next(c.pdf_style for c in matched if c.pdf_style
                        and (c.pdf_style.font_id, c.pdf_style.font_size) == body_style))
                ref.box = Box(bx[0], height-bx[3], bx[2], height-bx[1])
                ref.unicode, ref.first_line_indent, ref.layout_label = text, False, "reference"
                ref.debug_id = f"lf-reference-{page.page_number}-{entry['number']}"
                ref.pdf_paragraph_composition = [PdfParagraphComposition(pdf_same_style_unicode_characters=
                    PdfSameStyleUnicodeCharacters(pdf_style=ref.pdf_style, unicode=text))]
                # No model sees these independently placed source numbering glyphs.
                page.pdf_character.extend(c for c in matched if c.box.x2 <= bx[0] - .5)
                page.pdf_paragraph.append(ref)
                if parts:
                    pending.append((ref, parts, page.page_number + 1, entry['number']))
            page.pdf_paragraph[:] = [p for p in page.pdf_paragraph if p.pdf_paragraph_composition]
            for paragraph in page.pdf_paragraph:
                if paragraph.layout_label != "reference":
                    protect_math(paragraph, fonts)
            attach_formula_rules(page)
            # 上一步会按位置重新合并公式，边界整理必须放在它之后。
            words = page_words(page)
            for paragraph in page.pdf_paragraph:
                if paragraph.layout_label != "reference":
                    release_blank_formulas(paragraph)
                    reattach_hats(paragraph)
                    attach_script_bases(paragraph)
                    join_function_calls(paragraph)
                    # 先合并再归还：“Pool(h₀, …)”的左括号属于公式，不能先拆走。
                    join_bracketed_runs(paragraph)
                    if release_edge_brackets(paragraph, words):
                        # “∼ a single”拆出冠词后，剩下的约等号才看得出是修饰单词。
                        release_blank_formulas(paragraph)
                    anchor_lone_scripts(paragraph)
        if pending:
            def translate(item):
                ref, parts, page_number, number = item
                previous = getattr(self.translator, "location", "文档")
                self.translator.location = f"原始第 {page_number} 页 · 参考文献 {number}"
                try:
                    context = "Reference title only; keep all formulas and element symbols unchanged."
                    if hasattr(self.translator, "gate"):
                        result = self.translator.translate_fragment(parts[1], context, part="参考文献题名")
                    else:
                        result = self.translator.translate_fragment(parts[1], context)
                    return parts[0] + result + parts[2]
                finally:
                    self.translator.location = previous
            maximum = getattr(getattr(self.translator, "gate", None), "maximum", 1)
            # Only network work is concurrent; PDF objects are updated in order.
            with ThreadPoolExecutor(max_workers=maximum) as pool:
                futures = [pool.submit(translate, item) for item in pending]
                try:
                    for item, future in zip(pending, futures):
                        text = future.result()
                        ref = item[0]
                        ref.unicode = text
                        ref.pdf_paragraph_composition[0].pdf_same_style_unicode_characters.unicode = text
                except BaseException:
                    for future in futures:
                        future.cancel()
                    raise

    def detach_references(self, docs):
        removed = []
        for page in docs.page:
            refs = [(i, p) for i, p in enumerate(page.pdf_paragraph) if p.layout_label == "reference"]
            page.pdf_paragraph[:] = [p for p in page.pdf_paragraph if p.layout_label != "reference"]
            removed.append((page, refs))
        return removed

    @staticmethod
    def restore_references(removed):
        for page, refs in removed:
            for i, paragraph in refs:
                page.pdf_paragraph.insert(min(i, len(page.pdf_paragraph)), paragraph)
