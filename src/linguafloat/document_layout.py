"""Conservative paragraph layout policy for BabelDOC 0.6.2.

Only this worker's adapter is patched; installed engine files are never edited.
Coordinates in this module use PDF's bottom-left origin.
"""
from __future__ import annotations

import copy
import json
import re
import threading
from collections import defaultdict

from linguafloat.document_core import Cancelled, DocumentError
from linguafloat.document_paragraph_id import ParagraphIdentityRegistry, ParagraphIdMap, ParagraphIdSet


def _validated_repair_key(translator, digest, location, ti):
    """Local-only cache key, separate from raw batch replies and bound to native slots."""
    if not digest or not location:
        return None
    slots = []
    for ph in ti.placeholders:
        if hasattr(ph, 'placeholder'):
            chars = ''.join(c.char_unicode or '' for c in ph.formula.pdf_character) if ph.formula else None
            slots.append((ph.placeholder, chars))
        else:
            slots.append(ph.to_dict())
    msg = translator.messages(ti.unicode)
    msg[0]['content'] += ' Local validated paragraph v1: ' + json.dumps([digest, location, slots], ensure_ascii=False)
    return translator.cache_key(msg)


def keep_email_units_together(units):
    # The engine treats @ and dots as break points. Its look-ahead must
    # measure the complete address before placing the first character.
    chars = [u.try_get_unicode() for u in units]
    text = ''.join(c if c and len(c) == 1 else '\ufffc' for c in chars)
    addresses = []
    for m in re.finditer(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', text, re.ASCII):
        addresses.append(m[0])
        for unit in units[m.start():m.end()]:
            unit.can_break_line_cache = False
    return addresses


def keep_decimal_units_together(units):
    """Use the layout look-ahead even when a decimal crosses a formula boundary."""
    chunks, owners = [], []
    for index, unit in enumerate(units):
        text = unit.try_get_unicode()
        formula = unit.formular
        if not text and formula and not (formula.pdf_curve or formula.pdf_form):
            text = ''.join(c.char_unicode or '' for c in formula.pdf_character)
            # 引文上标不是小数的一部分；但“α_SH = 0|.113”整式也可能带角标标记，要照常处理。
            if formula.is_corner_mark and not re.search(r'[A-Za-zα-ωΑ-Ω]\s*[=<>≤≥≈∼~]\s*[-+\u2212]?\d+\s*$', text):
                text = ''
        text = text or '\ufffc'
        chunks.append(text)
        owners.extend([index] * len(text))
    comparison = False
    for match in re.finditer(r'(?P<comparison>(?:[（(]\s*)?[<>≤≥]\s*\d+\.\d+\s*[ΩΩ]\s*[·∙・⋅]\s*cm\b)'
                             r'|(?<![A-Za-z0-9_.])[-+\u2212]?\d+\.\d+', ''.join(chunks)):
        start, end = owners[match.start()], owners[match.end()-1]
        if start != end:
            for unit in units[start:end+1]:
                unit.can_break_line_cache = False
            comparison |= bool(match['comparison'])
    return comparison


# 下标可以是整数、分数、小数或 x：Nb2FeB2、Co1/4TaSe2、Co0.28NbSe2、CoxNbSe2。
_SUBSCRIPT = r'(?:\d+/\d+|\d+\.\d+|\d+|x)?'
_CHEMICAL = re.compile(rf'(?<![A-Za-z0-9])(?=[A-Za-z0-9/.]*[A-Z][a-z]?\d)(?:[A-Z][a-z]?{_SUBSCRIPT}){{2,}}(?![A-Za-z0-9])')


def keep_chemical_units_together(units):
    """化学式一部分是文字、一部分是公式时，不在中间换行（如 Nb | 2FeB2、Co | 1/4TaSe2）。"""
    from linguafloat.document_scientific import _ELEMENT
    chunks, owners = [], []
    for index, unit in enumerate(units):
        text, formula = unit.try_get_unicode(), unit.formular
        if not text and formula and not (formula.pdf_curve or formula.pdf_form):
            text = ''.join(c.char_unicode or '' for c in formula.pdf_character)
        text = text or '\ufffc'
        chunks.append(text)
        owners.extend([index] * len(text))
    joined = False
    for match in _CHEMICAL.finditer(''.join(chunks)):
        if not re.fullmatch(rf'(?:{_ELEMENT}{_SUBSCRIPT})+', match[0]):
            continue
        members = sorted(set(owners[match.start():match.end()]))
        if len(members) > 1 and any(units[i].formular for i in members):
            for i in members:
                units[i].can_break_line_cache = False
            joined = True
    return joined


def emails_fit_lines(placed, addresses):
    from itertools import groupby
    lines = [''.join(u.try_get_unicode() or '\ufffc' for u in group)
             for _, group in groupby(placed, key=lambda u: round(u._lf_line_y, 2))]
    return all(sum(line.count(address) for line in lines) >= addresses.count(address)
               for address in set(addresses))


def bounds(value):
    box = getattr(value, "box", value)
    if box is None or any(getattr(box, k, None) is None for k in ("x", "y", "x2", "y2")):
        return None
    return (box.x, box.y, box.x2, box.y2)


def intersection(a, b):
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


class _SpatialGrid:
    """Exact 2D spatial hash grid for O(1) AABB obstacle collision checks."""
    __slots__ = ("cell", "buckets", "large", "boxes")

    def __init__(self, boxes, cell: float = 32.0):
        self.cell = cell
        self.buckets: dict[tuple[int, int], list[tuple[float, float, float, float]]] = {}
        self.large: list[tuple[float, float, float, float]] = []
        self.boxes = list(boxes)
        inv = 1.0 / cell
        for box in self.boxes:
            gx0 = int(box[0] * inv)
            gy0 = int(box[1] * inv)
            gx1 = int(box[2] * inv)
            gy1 = int(box[3] * inv)
            if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) > 16:
                self.large.append(box)
            else:
                for gx in range(gx0, gx1 + 1):
                    for gy in range(gy0, gy1 + 1):
                        key = (gx, gy)
                        bucket = self.buckets.get(key)
                        if bucket is None:
                            self.buckets[key] = [box]
                        else:
                            bucket.append(box)

    def candidates(self, box):
        inv = 1.0 / self.cell
        gx0 = int(box[0] * inv)
        gy0 = int(box[1] * inv)
        gx1 = int(box[2] * inv)
        gy1 = int(box[3] * inv)
        seen = set()
        for other in self.large:
            yield other
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                bucket = self.buckets.get((gx, gy))
                if not bucket:
                    continue
                for other in bucket:
                    oid = id(other)
                    if oid not in seen:
                        seen.add(oid)
                        yield other


class _SpatialObstacles:
    """Composite of a cached static page grid and per-paragraph dynamic boxes."""
    __slots__ = ("static_grid", "dynamic", "_dynamic_grid")

    def __init__(self, static_grid: _SpatialGrid, dynamic):
        self.static_grid = static_grid
        self.dynamic = list(dynamic)
        self._dynamic_grid = _SpatialGrid(self.dynamic) if len(self.dynamic) > 64 else None

    def __len__(self):
        return len(self.static_grid.boxes) + len(self.dynamic)

    def __iter__(self):
        yield from self.dynamic
        yield from self.static_grid.boxes

    def collides(self, box, original, *, tolerance: float, use_max_margin: bool) -> bool:
        bx0, by0, bx1, by1 = box
        dyn_iter = self._dynamic_grid.candidates(box) if self._dynamic_grid is not None else self.dynamic
        for other in dyn_iter:
            if other[2] <= bx0 or other[0] >= bx1 or other[3] <= by0 or other[1] >= by1:
                continue
            inter = intersection(box, other)
            if inter <= tolerance:
                continue
            orig_inter = intersection(original, other)
            limit = max(tolerance, orig_inter) if use_max_margin else orig_inter + tolerance
            if inter > limit:
                return True
        for other in self.static_grid.candidates(box):
            if other[2] <= bx0 or other[0] >= bx1 or other[3] <= by0 or other[1] >= by1:
                continue
            inter = intersection(box, other)
            if inter <= tolerance:
                continue
            orig_inter = intersection(original, other)
            limit = max(tolerance, orig_inter) if use_max_margin else orig_inter + tolerance
            if inter > limit:
                return True
        return False


def expanded_boxes(box, obstacles, page_box, *, redaction_boxes=()):
    """Small, bounded steps; reject new intersections, including thin rules."""
    from babeldoc.format.pdf.document_il import Box
    original = bounds(box)
    yield copy.copy(box)
    is_spatial = isinstance(obstacles, _SpatialObstacles)
    # Keep translated text away from graphic_source redaction rectangles by a font-descent
    # margin so PyMuPDF apply_redactions + whiteout never clips adjacent caption lines.
    buffered_redactions = [
        (r[0] - 1.0, r[1] - 2.5, r[2] + 1.0, r[3] + 3.0) for r in redaction_boxes
    ] if redaction_boxes else ()
    # If original sits tightly beneath a redaction rectangle (top edge within 3pt of bottom
    # of figure/table), offer small downward top-trim candidates so first-line ink can clear it.
    if redaction_boxes and any(
        original[2] > r[0] and original[0] < r[2] and 0.0 <= r[1] - original[3] < 3.0
        for r in redaction_boxes
    ):
        for trim in (2, 3):
            candidate = (original[0], original[1] - trim, original[2], original[3] - trim)
            if candidate[1] >= page_box[1] + 6 and candidate[3] > candidate[1] + 4:
                if is_spatial:
                    if not obstacles.collides(candidate, original, tolerance=.01, use_max_margin=False):
                        yield Box(*candidate)
                elif not any(intersection(candidate, other) > intersection(original, other) + .01 for other in obstacles):
                    yield Box(*candidate)
    for down, right, up in ((2, 0, 0), (4, 0, 0), (6, 0, 0), (10, 0, 0), (16, 0, 0),
                            (0, 2, 0), (0, 4, 0), (0, 8, 0), (0, 16, 0), (2, 4, 0), (4, 8, 0),
                            (0, 0, 2), (0, 0, 3), (0, 4, 2), (0, 8, 3), (0, 16, 3), (0, 24, 3),
                            (1, 0, 1), (1, 16, 1), (1, 24, 2)):
        candidate = (original[0], original[1] - down, original[2] + right, original[3] + up)
        if candidate[1] < page_box[1] + 6 or candidate[2] > page_box[2] - 6 or candidate[3] > page_box[3] - 6:
            continue
        if buffered_redactions and any(
            intersection(candidate, rb) > intersection(original, rb) + .01 for rb in buffered_redactions
        ):
            continue
        if is_spatial:
            if obstacles.collides(candidate, original, tolerance=.01, use_max_margin=False):
                continue
        elif any(intersection(candidate, other) > intersection(original, other) + .01 for other in obstacles):
            continue
        yield Box(*candidate)


def gutter_limit(original, obstacles, size):
    """多行正文向右扩框的上限：先稍缩字号，不把行尾推到紧贴右栏；没有右邻时不限。"""
    if original.y2-original.y <= size*3:
        return None
    neighbor = min((o[0] for o in obstacles if o[0] >= original.x2-1 and o[1] < original.y2 and o[3] > original.y),
                   default=None)
    return None if neighbor is None else max(original.x2+.5, neighbor-size*.8)


def centered_in_source(original, lines, page_box, size):
    """原稿里单独居中的一行或几行（论文题目、章标题）：每行都以页面中线对称，两侧留有明显空白。"""
    if not original or not page_box or not size:
        return False
    rows = [r for r in lines if original.x-2 <= r[0] and r[2] <= original.x2+2 and original.y-2 <= (r[1]+r[3])/2 <= original.y2+2]
    middle = (page_box[0]+page_box[2])/2
    if not 1 <= len(rows) <= 4 or any(abs((r[0]+r[2])/2-middle) > 2 for r in rows):
        return False
    # 整栏宽的正文行也关于中线对称，所以要求比正文左边距缩进；
    # 边距取本页反复出现的行首位置，不受页边竖排编号等零星文字影响。
    starts = [round(r[0]) for r in lines]
    margin = min((x for x in starts if sum(abs(x-other) <= 1 for other in starts) >= 3), default=min(starts))
    return min(r[0] for r in rows)-margin > 2


def center_lines(placed, box):
    """把已排好的各行移到原框正中；任何一行超出原框就整体不动。"""
    from linguafloat.document_geometry import shift_unit
    lines = {}
    for u in placed:
        lines.setdefault(round(getattr(u, '_lf_line_y', u.box.y), 3), []).append(u)
    moves = {}
    for key, line in lines.items():
        ink = [u.box for u in line if not u.is_space]
        if not ink:
            continue
        left, right = min(b.x for b in ink), max(b.x2 for b in ink)
        if right-left > box.x2-box.x:
            return placed
        moves[key] = (box.x+box.x2-left-right)/2
    return [shift_unit(u, 0, moves.get(round(getattr(u, '_lf_line_y', u.box.y), 3), 0)) for u in placed]


def font_scales(size, *, min_size=6.0):
    # Original small print may stay small, but body prose must not be shrunk below 6pt.
    floor = min(1.0, min_size / size) if size and size > 0 else 1.0
    yield 1.0
    value = .95
    while value > floor + 1e-6:
        yield value
        value = round(value - .05, 6)
    if floor < 1:
        yield floor


def _copy_passthrough_instruction(instruction, memo):
    """Copy the declared string value, not the engine's persistent node history.

    BabelDOC 0.6.2 defers graphic-state strings using LazyPassthroughInstruction.
    Its linked snapshots can exceed Python's recursion depth during deepcopy.
    Materialization already walks that history iteratively and preserves the
    clipping flags and suffixes. An immutable string needs no further copying.
    """
    value = instruction.materialize()
    memo[id(instruction)] = value
    return value


def split_numbered_rows(paragraph, words):
    """Recover separate source rows only for an exact sequence of styled text runs."""
    parts=paragraph.pdf_paragraph_composition
    if not paragraph.box or not parts or not all(c.pdf_same_style_unicode_characters for c in parts):return []
    strings=[c.pdf_same_style_unicode_characters.unicode or '' for c in parts]
    text=''.join(strings)
    if not re.match(r'^\s*1[.)、]',text):return []
    marks=list(re.finditer(r'(?<![\w.])([1-9]\d?)[.)、](?!\d)',text))
    nums=[int(m[1]) for m in marks]
    if len(nums)<3 or nums!=list(range(1,len(nums)+1)):return []
    x,y,x2,y2=bounds(paragraph)
    anchors=sorted([(int(s[:-1]),b) for s,b in words if re.fullmatch(r'[1-9]\d?[.)]',s)
                    and abs(b[0]-x)<3 and y-1<(b[1]+b[3])/2<y2+1],key=lambda item:-item[1][3])
    if [n for n,_ in anchors]!=nums:return []
    from babeldoc.format.pdf.document_il import Box
    out=[]
    for i,(m,(_,b)) in enumerate(zip(marks,anchors)):
        end=marks[i+1].start() if i+1<len(marks) else len(text)
        top=y2 if i==0 else (anchors[i-1][1][1]+b[3])/2
        bottom=y if i+1==len(anchors) else (b[1]+anchors[i+1][1][3])/2
        if bottom>=top:return []
        row=copy.copy(paragraph);row.box=Box(x,bottom,x2,top);row.first_line_indent=False
        row.unicode=text[m.start():end];row.pdf_paragraph_composition=[];pos=0
        for part,string in zip(parts,strings):
            lo=max(0,m.start()-pos);hi=min(len(string),end-pos);pos+=len(string)
            if lo<hi:
                piece=copy.copy(part);run=copy.copy(piece.pdf_same_style_unicode_characters)
                run.unicode=string[lo:hi];piece.pdf_same_style_unicode_characters=run;row.pdf_paragraph_composition.append(piece)
        out.append(row)
    return out


_ELEMENTS = frozenset({
    "H","He","Li","Be","B","C","N","O","F","Ne","Na","Mg","Al","Si","P","S","Cl","Ar",
    "K","Ca","Sc","Ti","V","Cr","Mn","Fe","Co","Ni","Cu","Zn","Ga","Ge","As","Se","Br","Kr",
    "Rb","Sr","Y","Zr","Nb","Mo","Tc","Ru","Rh","Pd","Ag","Cd","In","Sn","Sb","Te","I","Xe",
    "Cs","Ba","La","Ce","Pr","Nd","Pm","Sm","Eu","Gd","Tb","Dy","Ho","Er","Tm","Yb","Lu",
    "Hf","Ta","W","Re","Os","Ir","Pt","Au","Hg","Tl","Pb","Bi","Po","At","Rn",
    "Fr","Ra","Ac","Th","Pa","U","Np","Pu","Am","Cm","Bk","Cf","Es","Fm","Md","No","Lr",
})
_TWO_LETTER_PROSE = frozenset({
    "of","in","to","on","is","at","by","or","an","as","be","we","it","if","no","so","do","up",
    "he","me","my","us","go","vs","et","al","eq","no","ph",
})
_STYLE_RE = re.compile(r"</?style(?:\s+[^>]*)?>", re.I)
_SLOT_RE = re.compile(r"\{[vV]\d+\}")
_ELEM_SEQ_RE = re.compile(r"(?:[A-Z][a-z]?)+")


def _parse_elements(token: str) -> list[str] | None:
    out = []
    i, n = 0, len(token)
    while i < n:
        if i + 2 <= n and token[i:i+2] in _ELEMENTS:
            out.append(token[i:i+2])
            i += 2
        elif token[i:i+1] in _ELEMENTS:
            out.append(token[i:i+1])
            i += 1
        else:
            return None
    return out


def _is_non_prose_formula_label(text: str) -> bool:
    """Skip tiny pure chemical-formula or pure math-symbol labels (never skip prose)."""
    if not text:
        return False
    clean = _SLOT_RE.sub(" ", _STYLE_RE.sub("", text)).strip()
    if not clean or len(re.sub(r"\s+", "", clean)) > 40:
        return False
    if re.search(r"[\u3400-\u9fff]", clean):
        return False
    # Any 3+ consecutive Latin letters indicates prose/abbreviation, not a tiny symbol label.
    if re.search(r"[A-Za-z]{3,}", clean):
        return False
    tokens = re.findall(r"[A-Za-z]+|\d+(?:\.\d+)?|[^\sA-Za-z0-9]", clean)
    if not tokens:
        return False
    # Branch 1: pure chemical formula (e.g. "Mg 2 Fe Ir 5 B 2", "Ba2CoSi2O7")
    if all(re.fullmatch(r"[A-Za-z]+|\d+(?:\.\d+)?|[()\[\]·•\-+−]", t) for t in tokens):
        elem_count = 0
        has_elem_digit = False
        all_chem = True
        for idx, tok in enumerate(tokens):
            if tok[0].isalpha():
                parsed = _parse_elements(tok)
                if not parsed:
                    all_chem = False
                    break
                elem_count += len(parsed)
                if idx + 1 < len(tokens) and tokens[idx + 1][0].isdigit():
                    has_elem_digit = True
        if all_chem and elem_count >= 2 and has_elem_digit:
            return True
    # Branch 2: pure math/Greek symbol label (e.g. "− σx xx 2", "0 σx xx")
    has_math_sym = bool(re.search(r"[α-ωΑ-Ω−±×÷=≠≤≥∑∫∂∇√∞µμσρτφψωλθΔΣΩ]", clean))
    if has_math_sym:
        latin = [t for t in tokens if t[0].isalpha() and ord(t[0]) < 128]
        if all(len(t) <= 2 and t.lower() not in _TWO_LETTER_PROSE for t in latin):
            return True
    return False


class LayoutPolicy:
    def __init__(self, control, source=None, pages=None, translator=None):
        self.control = control
        self.continuations = defaultdict(list)
        self.continuation_indices = defaultdict(list)
        self.margin_references = defaultdict(list)
        self.continuation_layout = defaultdict(list)
        self.warnings = []
        self.records = []
        self.identities = ParagraphIdentityRegistry()
        self.geometry_repairs = []
        self.row_order_offsets = ParagraphIdMap(self.identities)
        self.retained_regions = defaultdict(list)
        self.original_boxes = ParagraphIdMap(self.identities)
        self.source_texts = ParagraphIdMap(self.identities)
        self.prepared = set()
        self.creator = None
        self.font_bindings = {}
        self.font_counter = 0
        self._saved = {}
        self.source_words = {}
        self.caption_words = {}
        self.native_blocks = {}
        self.contents_pages = set()
        self.contents_numbers = set()
        self.source_lines = {}
        self.source_characters = {}
        self.source_subscripts = {}
        self.source_structures = {}
        self.source_identifier_links = {}
        self.source_wrapped_uris = {}
        self.source_plot_bases = {}
        self.source_date_rows = {}
        self.source_page_sizes = {}
        self.frontmatter = {}
        self.recurring_footers = {}
        self.split_words = {}
        self.graphic_regions = {}
        self.before_layout = None
        self.scientific = None
        self.translation_failures = []
        self.stage_failures = []
        self.invariant_violations = []
        self.failed_paragraphs = ParagraphIdSet(self.identities)
        self.paragraph_pages = ParagraphIdMap(self.identities)
        self.active = threading.local()
        self.request_keys = ParagraphIdMap(self.identities, default_factory=set)
        self.review_trace = ParagraphIdMap(self.identities)
        self.compact_cell_floors = ParagraphIdMap(self.identities)
        self._page_static_grids = {}
        self.reference_boundary = {}
        if source and translator:
            from linguafloat.document_scientific import ScientificLayout
            self.scientific = ScientificLayout(source, translator, self.warnings)
        if source:
            import pymupdf
            with pymupdf.open(source) as document:
                from linguafloat.document_running_header import recurring_footers, recurring_imprints
                self.recurring_footers = recurring_footers(document)
                imprints = recurring_imprints(document)
                field_names = None
                last_contents = -2
                for number, page in enumerate(document):
                    if re.search(r'(?im)^\s*(?:table of contents|contents)\s*$', page.get_text()):
                        last_contents = number
                    if number-last_contents <= 1:
                        self.contents_pages.add(number)
                        if not self.contents_numbers:
                            from linguafloat.document_contents import printed_page_numbers
                            self.contents_numbers = printed_page_numbers(document)
                    if pages is not None and number not in pages:
                        continue
                    if not page.rotation and (page.cropbox.x0 or page.cropbox.y0):
                        inverse = ~page.transformation_matrix
                        self.caption_words[number] = [(w[4], tuple(pymupdf.Rect(w[:4]) * inverse))
                                                      for w in page.get_text('words')]
                    # Ignore ambiguous coordinate systems instead of removing text
                    # based on an unverified match in a rotated/cropped page.
                    if page.rotation or page.cropbox.x0 or page.cropbox.y0:
                        continue
                    height = page.rect.height
                    from linguafloat.document_native_blocks import plans
                    self.native_blocks[number] = plans(page)
                    from linguafloat.document_structure import source_structure
                    self.source_structures[number] = source_structure(page)
                    from linguafloat.document_native_identifiers import bullet_entries, document_field_names, list_envelopes
                    entries = bullet_entries(page)
                    if entries and any(not r.get('preserve_box') for r in entries):
                        if field_names is None:
                            if translator:
                                translator.control.checkpoint()
                            field_names = document_field_names(document)
                        entries = bullet_entries(page, field_names=field_names)
                    fields = [r for r in entries if r.get('preserve_box')]
                    envelopes = list_envelopes(page, entries)
                    self.source_structures[number]['list_entries'] = fields
                    self.source_structures[number]['list_envelopes'] = envelopes
                    for region in envelopes:
                        x0,y0,x1,y1 = region['box']
                        self.retained_regions[number].append(dict(box=[x0,height-y1,x1,height-y0],
                            kind='graphic_source', preserve_reason='list_envelope'))
                    for row in fields:
                        x0,y0,x1,y1 = row['preserve_box']
                        self.retained_regions[number].append(dict(box=[x0,height-y1,x1,height-y0],
                            kind='graphic_source', preserve_reason='list_field', actual_text=row.get('copy_text')))
                    if translator and translator.job.target == 'zh-Hans':
                        from linguafloat.document_inline_publication import rows
                        self.source_structures[number]['preserve'].extend(rows(page))
                    from linguafloat.document_publication import split_identifier_links
                    self.source_identifier_links[number] = split_identifier_links(page)
                    from linguafloat.document_publisher_footer import wrapped_uri_labels
                    self.source_wrapped_uris[number] = wrapped_uri_labels(page)
                    from linguafloat.document_publication import date_rows
                    self.source_date_rows[number] = date_rows(page)
                    self.source_page_sizes[number] = (page.rect.width,page.rect.height)
                    for footer_box, _ in self.recurring_footers.get(number, ()):
                        self.source_structures[number]['preserve'].append(dict(kind='recurring_footer', box=list(footer_box)))
                    for header_box, _ in imprints.get(number, ()):
                        self.source_structures[number]['preserve'].append(dict(kind='recurring_header', box=list(header_box)))
                    for region in self.source_structures[number]['preserve']:
                        x0,y0,x1,y1=region['box']
                        self.retained_regions[number].append(dict(box=[x0,height-y1,x1,height-y0],
                            kind='graphic_source', preserve_reason=region['kind']))
                    from linguafloat.document_frontmatter import plan_frontmatter
                    self.frontmatter[number] = plan_frontmatter(page)
                    self.source_words[number] = [(w[4], (w[0], height - w[3], w[2], height - w[1]))
                                                  for w in page.get_text("words")]
                    lines = [line for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]
                             for line in block.get("lines", [])]
                    self.source_lines[number] = [(r[0], height-r[3], r[2], height-r[1])
                                                 for line in lines for r in [line["bbox"]]]
                    spans = [s for line in lines for s in line["spans"]]
                    if any('inline-eq-' in s['text'] for s in spans):
                        from linguafloat.document_proof_fragments import plot_base_evidence, plotted_math_lines
                        self.source_plot_bases[number] = plot_base_evidence(plotted_math_lines(page))
                    candidates = []
                    for span in spans:
                        if span["size"] >= 8 or not re.fullmatch(r"[A-Za-z0-9]{1,12}", span["text"]):
                            continue
                        for base in spans:
                            if (re.fullmatch(r"[A-Za-z]", base["text"]) and base["size"] > span["size"] * 1.2
                                    and abs(span["bbox"][0] - base["bbox"][2]) < 3
                                    and .2 < abs(span["origin"][1] - base["origin"][1]) < base["size"]):
                                a = span["bbox"]
                                candidates.append((span["text"], (a[0], height - a[3], a[2], height - a[1])))
                                break
                    self.source_subscripts[number] = candidates
        from linguafloat.document_proof_fragments import resistivity_witnesses
        self.source_resistivity = resistivity_witnesses(self.source_words.values())

    def _static_page_grid(self, page):
        key = (id(page), len(getattr(page, "pdf_curve", ())), len(getattr(page, "pdf_character", ())))
        grid = self._page_static_grids.get(key)
        if grid is not None:
            return grid
        static_boxes = []
        height = page.cropbox.box.y2 - page.cropbox.box.y
        for area in self.frontmatter.get(page.page_number, []) + self.graphic_regions.get(page.page_number, []):
            from linguafloat.document_geometry import protected_pdf_box
            static_boxes.append(protected_pdf_box(area, height))
        if self.reference_boundary:
            from linguafloat.document_references import reference_boxes
            static_boxes.extend(
                self.reference_boundary.get('pdf_boxes', {}).get(str(page.page_number))
                or [(x0, height - y1, x1, height - y0) for x0, y0, x1, y1 in reference_boxes(self.reference_boundary, page.page_number)]
            )
        for name in ("pdf_figure", "pdf_form", "pdf_curve", "pdf_rectangle", "pdf_character"):
            for item in getattr(page, name, []):
                if name == "pdf_character" and not (item.char_unicode or "").strip():
                    continue
                box = bounds(getattr(item, "visual_bbox", None)) or bounds(item)
                if box:
                    # Give zero-width vector rules a real collision boundary.
                    static_boxes.append((box[0] - .3, box[1] - .3, box[2] + .3, box[3] + .3))
        grid = _SpatialGrid(static_boxes)
        self._page_static_grids[key] = grid
        return grid

    def _graphic_redaction_boxes(self, page):
        from linguafloat.document_geometry import protected_pdf_box
        height = page.cropbox.box.y2 - page.cropbox.box.y
        seen = set()
        out = []
        for area in self.graphic_regions.get(page.page_number, ()):
            box = protected_pdf_box(area, height)
            if box not in seen:
                seen.add(box)
                out.append(box)
        for region in self.retained_regions.get(page.page_number, ()):
            if region.get("kind") == "graphic_source" and region.get("box"):
                box = tuple(region["box"])
                if box not in seen:
                    seen.add(box)
                    out.append(box)
        return out

    def obstacles(self, page, paragraph):
        dynamic = [tuple(r["box"]) for r in self.retained_regions.get(page.page_number, [])]
        contents_row = '-toc' in str(getattr(paragraph, 'debug_id', None) or '')
        for other in page.pdf_paragraph:
            if other is paragraph:
                continue
            box = bounds(other)
            if box:
                if contents_row and '-toc' in str(getattr(other, 'debug_id', None) or ''):
                    # 目录行按原稿行距排列，下标略微探入邻行的字框不算相撞。
                    inset = min((box[3] - box[1]) * .2, 2.5)
                    box = (box[0], box[1] + inset, box[2], box[3] - inset)
                dynamic.append(box)
        static_grid = self._static_page_grid(page)
        if len(static_grid.boxes) + len(dynamic) > 64:
            return _SpatialObstacles(static_grid, dynamic)
        return dynamic + static_grid.boxes

    def prepare_page(self, page):
        if id(page) in self.prepared:
            return
        self.prepared.add(id(page))
        from linguafloat.document_publication import suppress_date_paragraphs
        removed_dates=suppress_date_paragraphs(page,
            self.source_date_rows.get(page.page_number,[]),
            self.source_page_sizes.get(page.page_number,(0,0)))
        if removed_dates:
            self.geometry_repairs.append(dict(page=page.page_number+1,
                                              kind='publication_date_group',runs=removed_dates))
        from linguafloat.document_publication import prune_split_identifier_suffixes
        pruned=prune_split_identifier_suffixes(page,self.source_identifier_links.get(page.page_number,[]))
        if pruned:
            self.geometry_repairs.append(dict(page=page.page_number+1,
                                              kind='source_identifier_suffixes',runs=pruned))
        from linguafloat.document_richtext import restore_cached_caption_markers
        restore_cached_caption_markers(page)
        from linguafloat.document_richtext import protect_author_identities
        protect_author_identities(page, self.source_structures.get(page.page_number, {}), cached=True)
        from linguafloat.document_structure import normalize_cjk_runs
        from linguafloat.document_formula_binding import bind_formulas, fit_running_page_number
        from linguafloat.document_native_review import record_runs
        from linguafloat.document_richtext import normalize_prose_spaces
        from linguafloat.document_publisher_footer import normalize_uri_run, access_notice_heading
        for paragraph in page.pdf_paragraph:
            if labels := self.source_wrapped_uris.get(page.page_number):
                runs=[]
                for part in paragraph.pdf_paragraph_composition:
                    if run := part.pdf_same_style_unicode_characters:
                        normalized = normalize_uri_run(run.unicode, labels)
                        if normalized != run.unicode:
                            run.unicode = normalized
                            self.geometry_repairs.append(dict(page=page.page_number+1, kind='wrapped_source_uri'))
                        runs.append(run)
                if paragraph.box and any(run.unicode.strip() in labels for run in runs):
                    b=paragraph.box
                    source=' '.join(w for w,(x,y,r,t) in self.source_words.get(page.page_number,())
                                    if b.x-1<=(x+r)/2<=b.x2+1 and b.y-1<=(y+t)/2<=b.y2+1)
                    idx=access_notice_heading([r.unicode for r in runs],source)
                    if idx is not None:
                        runs[idx].unicode=runs[idx].unicode.rstrip()+'：'
            if fit_running_page_number(paragraph,self.source_words.get(page.page_number,()),page.pdf_paragraph):
                self.geometry_repairs.append(dict(page=page.page_number+1,kind='running_page_number_width'))
            if self.pid(paragraph) not in self.failed_paragraphs and paragraph.layout_label in {'plain text','figure_caption','table_caption'} and not paragraph.vertical:
                from linguafloat.document_proof_fragments import repair_fragments,restore_plot_bases
                words=self.source_words.get(page.page_number,())
                self.geometry_repairs.extend(dict(page=page.page_number+1,**r) for r in restore_plot_bases(paragraph,self.source_plot_bases.get(page.page_number,())))
                self.geometry_repairs.extend(dict(page=page.page_number+1,**r) for r in repair_fragments(
                    paragraph,words,self.source_characters.get(page.page_number,()),self.source_resistivity))
                self.geometry_repairs.extend(dict(page=page.page_number+1,**r) for r in bind_formulas(paragraph,self.source_words.get(page.page_number,())))
            changed = normalize_cjk_runs(paragraph) + normalize_prose_spaces(paragraph)
            if changed:
                self.geometry_repairs.append(dict(page=page.page_number+1, kind='cjk_boundary_spaces', runs=changed))
        from linguafloat.document_native_blocks import reflow_captions, reflow_numbered, reflow_split_tokens
        self.geometry_repairs.extend(dict(page=page.page_number+1,**c) for c in
            reflow_split_tokens(page,self.source_words.get(page.page_number,()),self.source_lines.get(page.page_number,()),self.failed_paragraphs))
        self.geometry_repairs.extend(dict(page=page.page_number+1,**c) for c in
            reflow_numbered(page,self.native_blocks.get(page.page_number,()),self.failed_paragraphs,self.row_order_offsets,self.source_words.get(page.page_number,())))
        self.geometry_repairs.extend(dict(page=page.page_number+1,**c) for c in
            reflow_captions(page,self.native_blocks.get(page.page_number,()),self.failed_paragraphs,self.source_words.get(page.page_number,())))
        page.pdf_paragraph[:] = [p for p in page.pdf_paragraph if self.pid(p) not in self.failed_paragraphs]
        self.exclude_frontmatter(page)
        for paragraph in list(page.pdf_paragraph):
            replacement=split_numbered_rows(paragraph,self.source_words.get(page.page_number,()))
            if replacement:
                index=page.pdf_paragraph.index(paragraph)
                page.pdf_paragraph[index:index+1]=replacement
                offset=0
                for part_idx, row in enumerate(replacement):
                    row_sid = self.identities.derive(paragraph, row, part_idx)
                    self.row_order_offsets[row_sid]=offset
                    self.paragraph_pages[row_sid]=page
                    offset+=len(row.unicode)+1
                self.geometry_repairs.append(dict(page=page.page_number+1,kind='numbered_rows',count=len(replacement)))
        from babeldoc.format.pdf.document_il import Box
        from linguafloat.document_scientific import repair_cached_chemical_scripts
        from linguafloat.document_geometry import (
            join_fragmented_paragraphs,
            join_split_single_line_titles,
            attach_formula_rules,
            preserve_symbol_labels,
            restore_reference_styles,
        )
        self.geometry_repairs.extend(dict(page=page.page_number+1, **change) for change in
            join_split_single_line_titles(page, self.source_lines.get(page.page_number, [])))
        self.geometry_repairs.extend(dict(page=page.page_number+1, **change) for change in
            join_fragmented_paragraphs(page, self.source_words.get(page.page_number, []),
                                      self.source_characters.get(page.page_number, [])))
        repair_cached_chemical_scripts(page, self.source_words.get(page.page_number, []),
                                       self.source_characters.get(page.page_number, []))
        attached = attach_formula_rules(page)
        if attached:
            self.geometry_repairs.append(dict(page=page.page_number+1, kind="formula_rules", count=attached))
        preserved = preserve_symbol_labels(page, self.source_characters.get(page.page_number, []))
        if preserved:
            self.geometry_repairs.append(dict(page=page.page_number+1, kind="source_symbol_labels", count=preserved))
        restyled = restore_reference_styles(page, self.source_characters.get(page.page_number, []))
        if restyled:
            self.geometry_repairs.append(dict(page=page.page_number+1, kind="source_reference_style", count=restyled))
        self.remove_title_remnants(page)
        # Some titles are split into intersecting paragraph boxes. Join their
        # translated runs before layout; never delete text based on overlap alone.
        for first in list(page.pdf_paragraph):
            if first not in page.pdf_paragraph or not first.box or not first.pdf_style:
                continue
            size = first.pdf_style.font_size or 0
            if size < 16 or not any(c.pdf_same_style_unicode_characters for c in first.pdf_paragraph_composition):
                continue
            for second in list(page.pdf_paragraph):
                if first is second or not second.box or not second.pdf_style:
                    continue
                if abs((second.pdf_style.font_size or 0) - size) > .5:
                    continue
                if not any(c.pdf_same_style_unicode_characters for c in second.pdf_paragraph_composition):
                    continue
                a, b = bounds(first), bounds(second)
                smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
                if smaller <= 0 or intersection(a, b) < smaller * .5:
                    continue
                runs = sorted((first, second), key=lambda p: page.pdf_paragraph.index(p))
                compositions = [c for p in runs for c in p.pdf_paragraph_composition]
                text = " ".join(p.unicode or "" for p in runs)
                first.pdf_paragraph_composition = compositions
                first.unicode = text
                first.box = Box(min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                page.pdf_paragraph.remove(second)
                self.warnings.append(f"原始第 {page.page_number + 1} 页：合并重叠标题框，保留全部译文。")
        for paragraph in page.pdf_paragraph:
            if paragraph.box:
                self.original_boxes[self.pid(paragraph)] = copy.copy(paragraph.box)
                if self.scientific:
                    record_runs(self.scientific.translator,page.page_number,paragraph)

    def exclude_frontmatter(self,page):
        from linguafloat.document_frontmatter import paragraph_in_plan
        # Figures were filtered glyph-by-glyph before translation. Reapplying
        # the old paragraph-area threshold could delete captions on both sides
        # of a figure whose enclosing rectangle overlaps it.
        plans=self.frontmatter.get(page.page_number,[])
        height=page.cropbox.box.y2-page.cropbox.box.y
        page.pdf_paragraph[:]=[p for p in page.pdf_paragraph if not paragraph_in_plan(p,height,plans)]
        # Unicode-only engine fallbacks may have no source glyph list. Only
        # wholly contained paragraphs can safely be excluded by rectangle.
        figures = self.graphic_regions.get(page.page_number, [])
        from linguafloat.document_geometry import protected_pdf_box
        boxes = [protected_pdf_box(r,height) for r in figures]
        page.pdf_paragraph[:] = [p for p in page.pdf_paragraph if not (p.box and any(
            x0 <= p.box.x and p.box.x2 <= x1 and y0 <= p.box.y and p.box.y2 <= y1
            for x0,y0,x1,y1 in boxes))]

    def remove_title_remnants(self, page):
        titles = [p for p in page.pdf_paragraph if p.layout_label == "title" and p.box
                  and re.search(r"[\u4e00-\u9fff]", p.unicode or "")]
        for paragraph in list(page.pdf_paragraph):
            text = (paragraph.unicode or "").strip()
            if paragraph.layout_label in {'fallback_line','title'} and re.fullmatch(r'[A-Za-z]', text) and paragraph.box:
                x0, y0, x1, y1 = bounds(paragraph)
                middle = (y0+y1)/2
                words = self.source_words.get(page.page_number, [])
                matches = [(a,b,c,d) for word,(a,b,c,d) in words if len(word) >= 4 and word.isascii()
                           and word.isalpha() and word.endswith(text) and a < x0-.5 and b <= middle <= d
                           and abs(c-x1) <= 1.5]
                if len(matches) == 1:
                    a,b,c,d = matches[0]
                    owners=titles+[p for p in page.pdf_paragraph if p.layout_label=='abandon' and p.box and re.search('[㐀-鿿]',p.unicode or '')]
                    if any(p is not paragraph and p.xobj_id == paragraph.xobj_id and p.box.x <= a+.5
                           and abs(p.box.x2-x0) <= 1.5 and p.box.y <= middle <= p.box.y2
                           for p in owners):
                        from linguafloat.document_geometry import owns
                        from linguafloat.document_scientific import composition_chars
                        parts = paragraph.pdf_paragraph_composition
                        native = [ch.char_unicode for ch in self.source_characters.get(page.page_number, [])
                                  if ch.xobj_id == paragraph.xobj_id and owns(paragraph.box, ch)
                                  and (ch.char_unicode or '').strip()]
                        if ((not native or native == [text])
                                and not any(p.pdf_formula and (p.pdf_formula.pdf_curve or p.pdf_formula.pdf_form) for p in parts)
                                and all(ch.char_unicode in (text, ' ') for p in parts for ch in composition_chars(p))):
                            page.pdf_paragraph.remove(paragraph)
                            self.geometry_repairs.append(dict(page=page.page_number+1, kind='split_title_word_tail', box=[x0,y0,x1,y1]))
                            continue
            if paragraph.layout_label != "abandon" or not re.fullmatch(r"[A-Za-z]", text) or not paragraph.box:
                continue
            box = bounds(paragraph)
            if not any(intersection(box, bounds(p)) > 0 for p in titles):
                continue
            for word, source_box in self.source_words.get(page.page_number, []):
                if (len(word) > 3 and word.startswith(text) and word.isalpha()
                        and abs(source_box[0] - box[0]) < 3 and intersection(box, source_box) > 0):
                    page.pdf_paragraph.remove(paragraph)
                    self.warnings.append(f"原始第 {page.page_number + 1} 页：清除已核对的标题孤立首字母残留。")
                    break

    def formula_subscripts(self, docs):
        preserved = []
        for page in docs.page:
            for paragraph in page.pdf_paragraph:
                if paragraph.layout_label != "fallback_line" or not paragraph.box or not paragraph.pdf_style:
                    continue
                if (paragraph.pdf_style.font_size or 99) >= 8:
                    continue
                text = (paragraph.unicode or "").strip()
                for label, source_box in self.source_subscripts.get(page.page_number, []):
                    if text == label and intersection(bounds(paragraph), source_box) > 0 and abs(paragraph.box.x - source_box[0]) < 3:
                        preserved.append((paragraph, copy.deepcopy(paragraph), page.page_number))
                        break
        return preserved

    def normalize_dropcap(self, units, paragraph, page):
        if paragraph.layout_label not in {None, "plain text"}:
            return units
        translated = [u for u in units if u.unicode and not u.unicode.isspace()]
        if len(translated) < 20 or not re.search(r"[\u4e00-\u9fff]", "".join(u.unicode for u in translated)):
            return units
        from statistics import median
        body_size = median(u.font_size for u in translated[1:])
        first = translated[0]
        if first.font_size < body_size * 1.6:
            return units
        # A translated oversized first letter is a drop-cap style, not a formula.
        units = list(units)
        last_index = units.index(first)
        for index in range(last_index, len(units)):
            unit = units[index]
            if not unit.unicode or not unit.font_size or unit.font_size < body_size * 1.6:
                break
            replacement = copy.copy(unit)
            replacement.font_size = body_size
            replacement.style = paragraph.pdf_style
            replacement.box_cache = replacement.width_cache = replacement.height_cache = None
            units[index] = replacement
            last_index = index
        if last_index + 1 < len(units):
            following = units[last_index + 1]
            formula = following.formular
            if formula and formula.is_corner_mark and not formula.pdf_curve and not formula.pdf_form:
                tail = "".join(c.char_unicode or "" for c in formula.pdf_character).strip()
                for word, source_box in self.source_words.get(page.page_number, []):
                    if (len(word) == 1 and (word + tail).upper() in {"THE", "THIS", "THAT", "WITH", "WHEN", "FOR", "IN", "ON", "AS", "AN"}
                            and abs(source_box[0] - paragraph.box.x) < 3
                            and 0 <= formula.box.x - source_box[2] <= body_size
                            and source_box[1] < formula.box.y < source_box[3]):
                        units.pop(last_index + 1)
                        self.warnings.append(f"原始第 {page.page_number + 1} 页：清除首字下沉单词 {word + tail} 的尾部残留 {tail}。")
                        break
        self.warnings.append(f"原始第 {page.page_number + 1} 页：首字下沉译文恢复正文大小。")
        return units

    def apply(self, engine, paragraph, page, placed, box, scale):
        from babeldoc.format.pdf.document_il import PdfParagraphComposition
        paragraph.box, paragraph.scale = box, scale
        paragraph.pdf_paragraph_composition = []
        for unit in placed:
            chars, curves, forms = unit.render()
            if unit.unicode and unit.unicode.strip() and (not chars or not chars[0].pdf_character_id):
                raise DocumentError(f"[PDF 字体缺字] 原始第 {page.page_number + 1} 页\n"
                                    f"字符 {unit.unicode!r} 未能生成字形，未发布不完整结果。译文缓存保留。")
            paragraph.pdf_paragraph_composition.extend(PdfParagraphComposition(pdf_character=c) for c in chars)
            page.pdf_curve.extend(curves)
            page.pdf_form.extend(forms)

    def find(self, engine, paragraph, page, units, initial_scale=1, use_english_line_break=True, apply_layout=False):
        self.control.checkpoint()
        # This policy deliberately searches from original size at final placement.
        # The engine's preliminary scale is unused; do not run the same search twice.
        if not apply_layout:
            return 1.0, None
        if not paragraph.box:
            raise DocumentError(f"[PDF 段落缺少坐标] 原始第 {page.page_number + 1} 页，无法安全排版。")
        units = self.normalize_dropcap(units, paragraph, page) if apply_layout else units
        from linguafloat.document_formula_boundaries import unfold_inline_wrap
        units = [unfold_inline_wrap(u, paragraph, getattr(paragraph.pdf_style, 'font_size', 0)) if u.formular else u for u in units]
        if keep_decimal_units_together(units) | keep_chemical_units_together(units):
            use_english_line_break = True
        addresses = keep_email_units_together(units) if '@' in (paragraph.unicode or '') else []
        original = self.original_boxes.get(self.pid(paragraph), paragraph.box)
        obstacles = self.obstacles(page, paragraph)
        redaction_boxes = self._graphic_redaction_boxes(page)
        boxes = list(expanded_boxes(original, obstacles, bounds(page.cropbox), redaction_boxes=redaction_boxes))
        size = getattr(paragraph.pdf_style, "font_size", 10) or 10
        if paragraph.layout_label == "title":
            from babeldoc.format.pdf.document_il import Box
            # Short source headings need room for translated words within their
            # existing column, not an arbitrary eight-point horizontal cap.
            neighbors = [p.box for p in page.pdf_paragraph if p is not paragraph and p.box
                         and p.layout_label == "plain text" and abs(p.box.x-original.x) < size
                         and 0 <= original.y2-p.box.y2 <= size*5]
            if neighbors:
                candidate = Box(original.x, original.y, max(b.x2 for b in neighbors), original.y2)
                if not any(intersection(bounds(candidate), o) > intersection(bounds(original), o)+.01 for o in obstacles):
                    boxes = list(expanded_boxes(candidate, obstacles, bounds(page.cropbox), redaction_boxes=redaction_boxes)) + boxes
        # Some publisher columns leave a 30pt slot for three 9pt lines. The
        # previous 1.2 minimum forced these short paragraphs down to 6pt.
        # Try readable native size with a modest 1.1 leading first; the ink
        # and neighbor checks below still veto actual line collisions.
        compact_cell = (
            not paragraph.vertical
            and paragraph.layout_label != 'title'
            and size <= 8.5
            and (original.y2 - original.y) <= 10.5
            and len((paragraph.unicode or "").strip()) <= 45
            and bool(re.search(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]", paragraph.unicode or ""))
        )
        spacings = (1.3, 1.2, 1.1, 1.02) if compact_cell else (
            (1.3, 1.2, 1.1) if paragraph.layout_label == 'plain text' else (1.3, 1.2)
        )
        contents_row = '-toc' in str(getattr(paragraph, 'debug_id', None) or '')
        if contents_row:
            # 目录条目上下紧挨着：按原稿的单倍行距排，不向下一条目借空间，
            # 下标可以像原稿那样略微探入下一行的空白。
            spacings = (1.2, 1.1, 1.02)
            boxes = [b for b in boxes if b.y >= original.y - .5] or boxes
        min_floor = min(size, 4.8) if compact_cell else 6.0
        centered = (not paragraph.vertical and not contents_row and centered_in_source(
            original, self.source_lines.get(page.page_number, ()), bounds(page.cropbox), size))
        limit = gutter_limit(original, obstacles, size) if paragraph.layout_label == "plain text" else None
        for scale in font_scales(size, min_size=min_floor):
            self.control.checkpoint()
            for box in boxes:
                if scale > .8 and limit is not None and box.x2 > limit:
                    continue
                for spacing in spacings:
                    placed, fits = engine._layout_typesetting_units(units, box, scale, spacing, paragraph, use_english_line_break)
                    if not fits or not placed:
                        continue
                    if addresses and not emails_fit_lines(placed, addresses):
                        continue
                    from linguafloat.document_geometry import shift_unit, space_formula_lines
                    placed, fits = space_formula_lines(
                        placed, box, size*scale, *((-size*scale*.3,) if contents_row else ()))
                    fitted_box = box
                    if not fits and not paragraph.vertical:
                        ink = [u for u in placed if not u.is_space]
                        if ink and all(u.unicode and not u.formular for u in ink) and len({
                                round(getattr(u, '_lf_line_y', u.box.y), 3) for u in ink}) == 1:
                            # Latin source ink (e.g. titles and compact table cells without
                            # descenders) can be shorter than a single CJK line; safe_placement
                            # still vetoes any obstacle or page-edge collision below.
                            lift = box.y - min(u.box.y for u in ink)
                            if 0 < lift <= size * scale * .6:
                                from babeldoc.format.pdf.document_il import Box
                                fitted_box = Box(box.x, box.y, box.x2, box.y2 + lift)
                                placed = [shift_unit(u, lift) for u in placed]
                                fits = True
                    if not fits:
                        continue
                    if centered:
                        placed = center_lines(placed, original)
                    # The engine tests baselines only; also reject glyphs outside
                    # the page, new collisions, and vertically overlapping lines.
                    if not self.safe_placement(placed, bounds(original), obstacles, bounds(page.cropbox),
                                               redaction_boxes=redaction_boxes,
                                               line_overlap=size*scale*.3 if contents_row else 0):
                        continue
                    if apply_layout:
                        pid = self.pid(paragraph)
                        if compact_cell and size * scale < min(size, 6.0) - 1e-6:
                            self.compact_cell_floors[pid] = round(min_floor, 4)
                        else:
                            self.compact_cell_floors.pop(pid, None)
                        self.apply(engine, paragraph, page, placed, fitted_box, scale)
                        self.records.append(dict(page=page.page_number + 1, text=paragraph.unicode, role=paragraph.layout_label,
                                                 size=size * scale, original_size=size,
                                                 adjustment_reason='原区域安全排版需要局部缩小' if scale < 1 else '',
                                                 spacing=spacing, box=bounds(fitted_box),
                                                 expanded=bounds(fitted_box) != bounds(original)))
                    return scale, placed if apply_layout else None
        if not apply_layout:
            return 1.0, None
        self.defer(engine, paragraph, page, units)
        return paragraph.scale, None

    @staticmethod
    def safe_placement(placed, original, obstacles, page_box, *, redaction_boxes=(), line_overlap=0):
        lines = defaultdict(list)
        orig_area = max(0.0, (original[2] - original[0]) * (original[3] - original[1])) if original else 0.0
        active_redactions = [
            r for r in redaction_boxes
            if not (orig_area > 0.0 and intersection(original, r) / orig_area >= 0.5)
        ] if redaction_boxes else ()
        for unit in placed:
            box = bounds(unit)
            if not box:
                return False
            face = getattr(unit, "font", None)
            if getattr(unit, "unicode", None) and callable(getattr(face, "ink_padding", None)):
                left, top, right, bottom = face.ink_padding(unit.font_size)
                box = (box[0]-left, box[1]-bottom, box[2]+right, box[3]+top)
            if box[0] < page_box[0] - .5 or box[1] < page_box[1] - .5 or box[2] > page_box[2] + .5 or box[3] > page_box[3] + .5:
                return False
            if active_redactions and not getattr(unit, "is_space", False) and getattr(unit, "unicode", None):
                # Enforce zero overlap between translated glyphs (including PDF font
                # descent/ascent padding) and graphic_source redaction rectangles so
                # apply_redactions + whiteout never deletes adjacent caption spans.
                env = (box[0] - 0.5, box[1] - 2.2, box[2] + 0.5, box[3] + 1.5)
                if any(intersection(env, r) > 0.0 for r in active_redactions):
                    return False
            if isinstance(obstacles, _SpatialObstacles):
                if obstacles.collides(box, original, tolerance=.5, use_max_margin=True):
                    return False
            elif any(intersection(box, other) > max(.5, intersection(original, other)) for other in obstacles):
                return False
            if not getattr(unit, "is_space", False):
                lines[round(getattr(unit, "_lf_line_y", box[1]), 1)].append(box)
        baselines = sorted(lines, reverse=True)
        for upper, lower in zip(baselines, baselines[1:]):
            if upper - lower < .5:
                continue
            if any(intersection((a[0], a[1] + line_overlap, a[2], a[3]), b) > .5
                   for a in lines[upper] for b in lines[lower]):
                return False
        return True

    def defer(self, engine, paragraph, page, units):
        sid = self.pid(paragraph)
        original = self.original_boxes.get(sid, paragraph.box)
        from linguafloat.document_geometry import owns, box_of, union
        glyphs = [box_of(c) for c in self.source_characters.get(page.page_number, [])
                  if c.xobj_id == paragraph.xobj_id and (c.char_unicode or "").strip() and owns(original, c)]
        restore_box = union([original, *glyphs])
        # If the approved output contains no CJK and is identical to the original
        # source text (allowing CJK/ASCII punctuation normalization like ，/、/（/）),
        # restoring native glyphs preserves exact fidelity rather than an error.
        _punct = str.maketrans("，、；：（）【】。／", ",,;:()[]./")
        def _norm(s):
            t = re.sub(r"<style\b[^>]*>|</style\s*>", "", s or "")
            t = re.sub(r"\{[vV]\d+\}|[《》↓↑→←]", " ", t).translate(_punct)
            return re.sub(r"\s*([,;:()\[\]./&])\s*", r"\1", re.sub(r"\s+", " ", t)).strip()
        cand_norm = _norm(paragraph.unicode)
        src_norm = _norm(self.source_texts.get(sid, ""))
        if cand_norm and src_norm and cand_norm == src_norm and not re.search(r"[\u3400-\u9fff]", cand_norm):
            self.retained_regions[page.page_number].append(dict(
                box=bounds(restore_box), kind="graphic_source",
                preserve_reason="unchanged_non_cjk", coordinates="bottom-left"))
        else:
            reason = "按原字号、1.3/1.2 倍行距、安全扩框及字号下限尝试后仍放不下，继续扩框可能遮挡相邻内容"
            self.retained_regions[page.page_number].append(dict(
                box=bounds(restore_box), reason=reason, stage="排版", status="untranslated", coordinates="bottom-left"))
            self.warnings.append(f"原始第 {page.page_number + 1} 页，区域 {bounds(original)}：{reason}。"
                                 "已保留该处原文，未新增页面；位置见问题日志。")
        # Restore the original region at assembly, including its original fonts.
        # Keep its box as an obstacle for subsequent translated paragraphs.
        paragraph.unicode = ""
        paragraph.box = restore_box
        paragraph.pdf_paragraph_composition = []
        paragraph.scale = 1

    def pid(self, paragraph) -> str:
        return self.identities.get_or_create(paragraph)

    def retain_error(self, paragraph, error, stage):
        if isinstance(error, (Cancelled, KeyboardInterrupt, SystemExit, GeneratorExit)):
            raise error
        from linguafloat.document_failures import diagnostic
        record = diagnostic(error, stage)
        sid = self.pid(paragraph)
        if sid in self.failed_paragraphs:
            return
        page = self.paragraph_pages.get(sid)
        if page is None:
            raise error
        if stage.startswith(("翻译", "段落")) and self.scientific:
            translator = self.scientific.translator
            for key in self.request_keys.get(sid, ()):
                translator.store.discard(key)
        original = self.original_boxes.get(sid, paragraph.box)
        box = bounds(original) or bounds(page.cropbox)
        if not box:
            raise error
        self.failed_paragraphs.add(sid)
        record.update(box=box, status="untranslated", coordinates="bottom-left", paragraph_id=sid)
        self.retained_regions[page.page_number].append(record)
        summary_line = str(record.get("reason") or type(error).__name__).splitlines()[0][:160]
        self.stage_failures.append({
            "stage": stage,
            "page": page.page_number + 1,
            "paragraph_id": sid,
            "error_type": type(error).__name__,
            "summary": summary_line,
        })
        # The final PDF is restored from the source, not reconstructed glyphs.
        paragraph.unicode = ""
        paragraph.pdf_paragraph_composition = []
        self.warnings.append(f"原始第 {page.page_number + 1} 页：{record['reason']}；已保留原文。")

    def defer_to_supplement(self, engine, paragraph, page, units):
        """Legacy explicit supplement renderer; strict layout never calls this."""
        from babeldoc.format.pdf.document_il import Box, PdfParagraph, PdfParagraphComposition, PdfSameStyleUnicodeCharacters
        crop = bounds(page.cropbox)
        box = Box(crop[0] + 40, crop[1] + 48, crop[2] - 40, crop[3] - 76)
        remaining = list(units)
        continuation_scale = max(1, 11 / (getattr(paragraph.pdf_style, "font_size", 11) or 11))
        first_index = len(self.continuations[page.page_number]) + 1
        inline = False
        if len(paragraph.unicode or "") <= 80 and len(units) <= 100:
            compact_box = Box(box.x, box.y2 - 88, min(box.x + 140, box.x2), box.y2)
            placed, fits = engine._layout_typesetting_units(units, compact_box, continuation_scale, 1.3, paragraph, False)
            if (fits and placed and len(placed) == len(units)
                    and self.safe_placement(placed, bounds(compact_box), [], crop)):
                box, inline = compact_box, True
        while remaining:
            self.control.checkpoint()
            low, high = 1, len(remaining)
            best = None
            while low <= high:
                count = (low + high) // 2
                placed, fits = engine._layout_typesetting_units(remaining[:count], box, continuation_scale, 1.3, paragraph, False)
                if fits and placed and self.safe_placement(placed, bounds(box), [], crop):
                    best = (count, placed)
                    low = count + 1
                else:
                    high = count - 1
            if best is None:
                raise DocumentError(f"[PDF 续页仍无法容纳内容] 原始第 {page.page_number + 1} 页\n"
                                    "段落含超宽公式或异常字形，完整页面也放不下，未截断或发布结果。\n"
                                    "处理建议：检查该页公式或尝试阅读版；已有译文保留，可仅重新排版。")
            count, placed = best
            fragment = copy.copy(page)
            fragment.pdf_font = list(page.pdf_font)
            fragment.pdf_paragraph = []
            fragment.pdf_character, fragment.pdf_curve, fragment.pdf_form = [], [], []
            fragment.pdf_figure, fragment.pdf_rectangle, fragment.pdf_xobject = [], [], []
            temp = PdfParagraph(box=copy.copy(box), pdf_style=copy.deepcopy(paragraph.pdf_style), unicode=paragraph.unicode)
            self.apply(engine, temp, fragment, placed, box, continuation_scale)
            bindings = []
            aliases = {}
            for composition in temp.pdf_paragraph_composition:
                char = composition.pdf_character
                font_id = char.pdf_style.font_id
                if font_id not in engine.font_mapper.fontid2font:
                    key = (char.xobj_id, font_id)
                    if key not in aliases:
                        scope = next((x.pdf_font for x in page.pdf_xobject if x.xobj_id == char.xobj_id), page.pdf_font)
                        original_font = next((f for f in scope if f.font_id == font_id), None)
                        if not original_font or not original_font.xref_id or not original_font.encoding_length:
                            raise DocumentError(f"[PDF 续页字体缺失] 原始第 {page.page_number + 1} 页，"
                                                "无法定位公式/字符原始字体。未发布不完整结果，译文缓存保留。")
                        self.font_counter += 1
                        alias = f"LFContinuation{self.font_counter}"
                        replacement_font = copy.copy(original_font)
                        replacement_font.font_id = alias
                        fragment.pdf_font.append(replacement_font)
                        aliases[key] = alias
                        bindings.append((alias, original_font.xref_id))
                    char.pdf_style = copy.copy(char.pdf_style)
                    char.pdf_style.font_id = aliases[key]
                char.xobj_id = -1
                fragment.pdf_character.append(char)
            self.font_bindings[id(fragment)] = bindings
            # Forms from nested resources need an explicit remap. Refuse rather
            # than silently losing vector equations or drawing the wrong object.
            if any(getattr(obj, "xobj_id", None) not in (None, -1) for obj in fragment.pdf_form + fragment.pdf_curve):
                raise DocumentError(f"[PDF 复杂公式续页受限] 原始第 {page.page_number + 1} 页包含嵌套图形资源，"
                                    "暂不能安全迁移。未发布不完整结果；译文缓存保留。")
            self.continuations[page.page_number].append(fragment)
            extent = (min(u.box.x for u in placed), min(u.box.y for u in placed),
                      max(u.box.x2 for u in placed), max(u.box.y2 for u in placed))
            self.continuation_layout[page.page_number].append(dict(box=extent, inline=inline))
            remaining = remaining[count:]
            if len(self.continuations[page.page_number]) > 500:
                raise DocumentError("单页译文超过 500 张续页，已停止排版；译文缓存保留。")
        marker = f"[P{page.page_number + 1}-{first_index}]"
        original = self.original_boxes.get(self.pid(paragraph), paragraph.box)
        if inline:
            self.margin_references[page.page_number].append(
                dict(marker=marker, box=bounds(original), content_index=first_index - 1))
        obstacles = self.obstacles(page, paragraph)
        boxes = list(expanded_boxes(original, obstacles, crop))
        # Keep original small-print size, but never reduce it to force a reference.
        size = min(8, getattr(paragraph.pdf_style, "font_size", 8) or 8)
        fonts = {f.font_id: f for f in page.pdf_font}
        fonts.update(engine.font_mapper.fontid2font)
        for xobj in page.pdf_xobject:
            fonts[xobj.xobj_id] = {**fonts, **{f.font_id: f for f in xobj.pdf_font}}
        for label in (marker, f"[{first_index}]"):
            reference = copy.copy(paragraph)
            reference.unicode = label
            style = copy.deepcopy(paragraph.pdf_style)
            style.font_size = size
            reference.pdf_paragraph_composition = [PdfParagraphComposition(
                pdf_same_style_unicode_characters=PdfSameStyleUnicodeCharacters(unicode=label, pdf_style=style))]
            marker_units = engine.create_typesetting_units(reference, fonts)
            for candidate in boxes:
                self.control.checkpoint()
                placed, fits = engine._layout_typesetting_units(marker_units, candidate, 1, 1.2, reference, False)
                if not fits or len(placed) != len(marker_units) or not placed:
                    continue
                if len({round(unit.box.y, 1) for unit in placed}) != 1:
                    continue
                if not self.safe_placement(placed, bounds(original), obstacles, crop):
                    continue
                paragraph.unicode = label
                self.apply(engine, paragraph, page, placed, candidate, 1)
                destination = "同页补充栏" if inline else "合并续页"
                self.warnings.append(f"原始第 {page.page_number + 1} 页：译文移至{destination} {marker}，原位置标记为 {label}。")
                return
        # Never draw an unreadable reference or force it over nearby content.
        # The assembly stage adds a separate gutter without shrinking the page.
        if not inline:
            self.margin_references[page.page_number].append(dict(marker=marker, box=bounds(original)))
        paragraph.unicode = ""
        paragraph.pdf_paragraph_composition = []
        paragraph.scale = 1
        destination = "同页右侧补充栏" if inline else "合并续页"
        self.warnings.append(f"原始第 {page.page_number + 1} 页：小区域无法安全容纳标记 {marker}，"
                             f"对应编号及原文位置已列入右侧引用栏，完整译文保存在{destination}。")

    def release_chunk_memory(self, chunk_pages):
        """Free per-chunk IL/grid caches after a chunk PDF has been written to disk."""
        done = set(chunk_pages)
        for number in done:
            self._page_static_grids.pop(number, None)
            self.continuations.pop(number, None)
            if isinstance(self.source_characters, dict):
                self.source_characters.pop(number, None)
        # Drop live IL Page / PDFCreater references from finished chunks so gc.collect()
        # reclaims chunk IL trees before the next chunk begins.
        if hasattr(self, "paragraph_pages") and hasattr(self.paragraph_pages, "items"):
            stale_pids = [
                pid for pid, pg in list(self.paragraph_pages.items())
                if getattr(pg, "page_number", None) in done
            ]
            for pid in stale_pids:
                self.paragraph_pages.pop(pid, None)
        if hasattr(self, "font_bindings") and isinstance(self.font_bindings, dict):
            self.font_bindings.clear()
        self.creator = None

    def append_continuations(self, pdf, config):
        pending = [
            (number, fragments)
            for number, fragments in sorted(self.continuations.items())
            if number not in self.continuation_indices
        ]
        if not pending:
            return
        for number, fragments in pending:
            for index, fragment in enumerate(fragments):
                self.control.checkpoint()
                # Copy font/resource dictionaries, then replace the entire content
                # stream. Equations keep their original glyphs and relative positions.
                pdf.fullcopy_page(number)
                new_number = len(pdf) - 1
                fragment.page_number = new_number
                for widget in list(pdf[new_number].widgets() or []):
                    pdf[new_number].delete_widget(widget)
                for annot in list(pdf[new_number].annots() or []):
                    pdf[new_number].delete_annot(annot)
                for link in pdf[new_number].get_links():
                    pdf[new_number].delete_link(link)
                for alias, xref in self.font_bindings.get(id(fragment), []):
                    pdf.xref_set_key(pdf[new_number].xref, f"Resources/Font/{alias}", f"{xref} 0 R")
                available = self.creator.get_available_font_list(pdf, fragment)
                encoded = {f.font_id for f in fragment.pdf_font if f.encoding_length}
                missing = {c.pdf_style.font_id for c in fragment.pdf_character
                           if c.pdf_character_id is not None and
                           (c.pdf_style.font_id not in available or c.pdf_style.font_id not in encoded)}
                if missing:
                    raise DocumentError(f"[PDF 续页字体未嵌入] 原始第 {number + 1} 页，无法绘制全部字符。"
                                        "已阻止不完整输出；译文缓存保留。")
                self.creator.update_page_content_stream(False, fragment, pdf, config)
                pdf[new_number].insert_text((40, 24), f"Original page {number + 1} | Continuation P{number + 1}-{index + 1}", fontsize=9)
                self.continuation_indices[number].append(new_number)

    def __enter__(self):
        from babeldoc.format.pdf.document_il.frontend.il_creater_active_support import LazyPassthroughInstruction
        from babeldoc.format.pdf.document_il.midend.typesetting import Typesetting, TypesettingUnit
        from babeldoc.format.pdf.document_il.backend.pdf_creater import PDFCreater
        from babeldoc.format.pdf.document_il.utils.fontmap import FontMapper
        from babeldoc.format.pdf.document_il.midend.il_translator import ILTranslator
        from babeldoc.format.pdf.document_il.midend.il_translator_llm_only import ILTranslatorLLMOnly
        self._saved = dict(relocate=TypesettingUnit.relocate, find=Typesetting._find_optimal_scale_and_layout,
                           break_width=Typesetting._get_width_before_next_break_point,
                           document=Typesetting.typesetting_document, write=PDFCreater.write,
                           add_font=FontMapper.add_font, units=Typesetting.create_typesetting_units,
                           translate=ILTranslator.translate, translate_llm=ILTranslatorLLMOnly.translate,
                           paragraph=ILTranslator.translate_paragraph, batch=ILTranslatorLLMOnly.translate_paragraph,
                           pre_translate=ILTranslator.pre_translate_paragraph,
                           translate_input=ILTranslator.get_translate_input,
                           typeset_paragraph=Typesetting.render_paragraph,
                           post_translate=ILTranslator.post_translate_paragraph,
                           passthrough_copy=LazyPassthroughInstruction.__dict__.get("__deepcopy__"))
        policy = self
        locations = ParagraphIdMap(policy.identities)
        removed_headers = {}
        from linguafloat.document_running_header import numbered_paragraphs

        def relocate(unit, x, y, scale):
            result = policy._saved["relocate"](unit, x, y, scale)
            result._lf_line_y = y
            return result

        def break_width(engine, units, scale):
            width = policy._saved['break_width'](engine, units, scale)
            # BabelDOC 0.6.2 includes the current glyph, which its caller already adds.
            return max(0, width - units[0].width * scale) if width else 0

        def document(engine, docs):
            if policy.translation_failures:
                raise policy.translation_failures[0]
            if policy.before_layout:
                policy.before_layout(engine, docs)
            for page in docs.page:
                for paragraph in page.pdf_paragraph:
                    policy.paragraph_pages[policy.pid(paragraph)] = page
                policy.prepare_page(page)
            from linguafloat.document_leaders import align_contents_numbers, take_leaders, refill_leaders
            leaders = [(page, take_leaders(page)) for page in docs.page]
            try:
                return policy._saved["document"](engine, docs)
            finally:
                for page, dots in leaders:
                    refill_leaders(page, dots, lambda p: policy.original_boxes.get(policy.pid(p)))
                    align_contents_numbers(page, policy.source_words.get(page.page_number, ()),
                                           lambda p: policy.original_boxes.get(policy.pid(p)))

        def write(creator, *args, **kwargs):
            policy.creator = creator
            return policy._saved["write"](creator, *args, **kwargs)

        def add_font(mapper, pdf, docs):
            extended = copy.copy(docs)
            extended.page = [*docs.page, *(p for fragments in policy.continuations.values() for p in fragments)]
            return policy._saved["add_font"](mapper, pdf, extended)

        def create_units_impl(engine, paragraph, fonts):
            from linguafloat.document_scientific import normalize_formula_baseline
            size = paragraph.pdf_style.font_size if paragraph.pdf_style else 0
            for part in paragraph.pdf_paragraph_composition:
                formula = part.pdf_formula
                if formula and formula.box and size:
                    normalize_formula_baseline(formula, size)
                    height = formula.box.y2 - formula.box.y
                    if height > size * 1.5 and (formula.y_offset or 0) < -(height-size)/2:
                        formula.y_offset = -(height-size)/2
            adapted = paragraph
            if any(part.pdf_character for part in paragraph.pdf_paragraph_composition):
                from babeldoc.format.pdf.document_il import PdfLine, PdfParagraphComposition
                # BabelDOC 0.6.2's bare-character branch reads a nonexistent
                # PdfParagraph.debug_info. Its line branch keeps the same glyphs.
                adapted = copy.copy(paragraph)
                policy.identities.inherit(paragraph, adapted)
                adapted.pdf_paragraph_composition = [
                    PdfParagraphComposition(pdf_line=PdfLine(
                        box=part.pdf_character.box, pdf_character=[part.pdf_character]))
                    if part.pdf_character else part
                    for part in paragraph.pdf_paragraph_composition]
            units = policy._saved["units"](engine, adapted, fonts)
            for unit in units:
                f = unit.formular
                if f and (f.is_corner_mark or (f.y_offset or 0) > size*.15):
                    text = ''.join(c.char_unicode or '' for c in f.pdf_character).strip()
                    small = all(c.pdf_style and (c.pdf_style.font_size or size) < size*.85 for c in f.pdf_character)
                    if small and re.fullmatch(r'\d+(?:\s*[,–−-]\s*\d+)*', text):
                        # Citation superscripts attach to prose, without the
                        # engine's CJK/non-CJK quarter-em gap on either side.
                        unit.mixed_character_blacklist_cache = True
            expected = "".join(c.pdf_same_style_unicode_characters.unicode or ""
                               for c in paragraph.pdf_paragraph_composition if c.pdf_same_style_unicode_characters).replace("\n", "")
            actual = "".join(u.unicode for u in units if u.unicode)
            if actual != expected:
                raise DocumentError("[PDF 字体映射丢字] 部分译文没有对应字体，已停止发布。\n"
                                    f"段落片段：{(paragraph.unicode or '')[:100]}\n"
                                    "处理建议：检查文档字体组件是否完整；译文缓存保留，可仅重新排版。")
            return units

        def create_units(engine, paragraph, fonts):
            if policy.pid(paragraph) in policy.failed_paragraphs:
                return []
            try:
                return create_units_impl(engine, paragraph, fonts)
            except Cancelled:
                raise
            except Exception as error:
                policy.retain_error(paragraph, error, "字体/排版")
                return []

        def translated(engine, docs, method):
            for page in docs.page:
                from linguafloat.document_geometry import (
                    split_source_columns, exclude_graphic_glyphs, join_split_single_line_titles,
                    restore_lost_brackets, repair_edge_clipped_words, normalize_spacing_diacritics, drop_false_spaces,
                    join_clipped_line_heads, join_hyphenated_paragraphs,
                )
                from linguafloat.document_native_blocks import repair_linked_rows
                policy.geometry_repairs.extend(
                    dict(page=page.page_number+1, **c)
                    for c in repair_edge_clipped_words(page, policy.graphic_regions.get(page.page_number, ()))
                )
                policy.geometry_repairs.extend(
                    dict(page=page.page_number+1, **c)
                    for c in restore_lost_brackets(page, policy.graphic_regions.get(page.page_number, ()))
                )
                diacritic_count = normalize_spacing_diacritics(page)
                if diacritic_count:
                    policy.geometry_repairs.append(dict(page=page.page_number+1, kind="normalized_spacing_diacritics", count=diacritic_count))
                false_spaces = drop_false_spaces(page)
                if false_spaces:
                    policy.geometry_repairs.append(dict(page=page.page_number+1, kind="dropped_false_spaces", count=false_spaces))
                policy.geometry_repairs.extend(dict(page=page.page_number+1, **c) for c in
                    (*join_clipped_line_heads(page), *join_hyphenated_paragraphs(page)))
                policy.geometry_repairs.extend(dict(page=page.page_number+1,**c) for c in
                    repair_linked_rows(page,policy.native_blocks.get(page.page_number,())))
                policy.geometry_repairs.extend(split_source_columns(page, policy.source_lines.get(page.page_number, [])))
                from linguafloat.document_frontmatter import split_masthead_rows
                policy.geometry_repairs.extend(dict(page=page.page_number+1, **c) for c in split_masthead_rows(page))
                policy.geometry_repairs.extend(dict(page=page.page_number+1, **c) for c in
                    join_split_single_line_titles(page, policy.source_lines.get(page.page_number, [])))
                from linguafloat.document_leaders import split_leader_rows
                toc_changes = split_leader_rows(page, policy.source_words.get(page.page_number, ()))
                if not toc_changes and page.page_number in policy.contents_pages:
                    from linguafloat.document_contents import split_contents
                    toc_changes = split_contents(page, policy.source_words.get(page.page_number, ()), policy.contents_numbers)
                if toc_changes:
                    policy.geometry_repairs.extend(dict(page=page.page_number+1, **change) for change in toc_changes)
                    toc_offset = 0
                    for p in page.pdf_paragraph:
                        if isinstance(getattr(p, 'debug_id', None), str) and '-toc' in p.debug_id:
                            toc_offset += 1000
                            policy.row_order_offsets[policy.pid(p)] = toc_offset
                from linguafloat.document_structure import split_structures
                structure = policy.source_structures.get(page.page_number, dict(headings=[], authors=[], preserve=[]))
                exclude_graphic_glyphs(page, structure.get('list_envelopes', []))
                policy.geometry_repairs.extend(dict(page=page.page_number+1, **c) for c in split_structures(page, structure))
                exclude_graphic_glyphs(page, policy.graphic_regions.get(page.page_number, []))
                exclude_graphic_glyphs(page, [r for r in structure['preserve'] if r['kind'] in {'identifier', 'recurring_footer'}])
                before = list(page.pdf_paragraph)
                exclude_graphic_glyphs(page, [r for r in structure['preserve'] if r['kind'] == 'recurring_header'])
                left = {policy.pid(p) for p in page.pdf_paragraph}
                removed_headers[page.page_number] = [{policy.pid(q) for q in before[i+1:]} for i, p in enumerate(before)
                                                     if policy.pid(p) not in left]
                exclude_graphic_glyphs(page, policy.frontmatter.get(page.page_number, ()))
                policy.exclude_frontmatter(page)
                from linguafloat.document_references import filter_layout_paragraphs
                for paragraph in page.pdf_paragraph:
                    policy.paragraph_pages[policy.pid(paragraph)] = page
                filter_layout_paragraphs(page, policy.reference_boundary, policy.retain_error)
                from linguafloat.document_geometry import attach_detached_citations, repair_split_captions
                policy.geometry_repairs.extend(dict(page=page.page_number+1, **c) for c in attach_detached_citations(page))
                policy.geometry_repairs.extend(dict(page=page.page_number+1, **c) for c in
                    repair_split_captions(page, policy.caption_words.get(page.page_number,
                                          policy.source_words.get(page.page_number, [])),
                                          policy.native_blocks.get(page.page_number, [])))
                for index, paragraph in numbered_paragraphs(page.pdf_paragraph, removed_headers.get(page.page_number, ()), policy.pid):
                    locations[policy.pid(paragraph)] = f"原始第 {page.page_number + 1} 页 · 段落 {index}"
            translator = policy.scientific.translator if policy.scientific else None
            if translator and hasattr(translator, "set_source_context"):
                from linguafloat.document_context import SourceBlock
                blocks, section = [], ""
                for page in docs.page:
                    for paragraph in page.pdf_paragraph:
                        role = paragraph.layout_label or "body"
                        if role == "title":
                            section = paragraph.unicode or ""
                        blocks.append(SourceBlock(paragraph.unicode or "", role, section))
                translator.set_source_context(blocks)
            from linguafloat.document_richtext import remember_caption_markers, restore_source_styles
            caption_markers = {id(page): remember_caption_markers(page) for page in docs.page}
            if policy.scientific:
                policy.scientific.prepare(docs)
            for page in docs.page:
                restore_source_styles(page, caption_markers[id(page)])
                from linguafloat.document_richtext import protect_author_identities
                count = protect_author_identities(page, policy.source_structures.get(page.page_number, {}))
                if count:
                    policy.geometry_repairs.append(dict(page=page.page_number+1, kind='author_identity_anchors', count=count))
            for page in docs.page:
                for index, paragraph in numbered_paragraphs(page.pdf_paragraph, removed_headers.get(page.page_number, ()), policy.pid):
                    policy.paragraph_pages[policy.pid(paragraph)] = page
                    policy.original_boxes[policy.pid(paragraph)] = copy.copy(paragraph.box)
                    policy.source_texts[policy.pid(paragraph)] = paragraph.unicode or ""
                    locations[policy.pid(paragraph)] = f"原始第 {page.page_number + 1} 页 · 段落 {index}"
            from linguafloat.document_pipeline_invariants import check_page_invariants
            for page in docs.page:
                policy.invariant_violations.extend(
                    check_page_invariants(page, stage="pre_translate_layout", failed_ids=policy.failed_paragraphs)
                )
            from linguafloat.document_split_words import find_split_words
            policy.split_words = {policy.pid(p): change for p, change in find_split_words(docs.page)}
            references = policy.scientific.detach_references(docs) if policy.scientific else []
            preserved = policy.formula_subscripts(docs)
            source_pairs = ParagraphIdMap(policy.identities)
            for page in docs.page:
                for p in page.pdf_paragraph:
                    source_pairs[policy.pid(p)] = (page.page_number, p.unicode or "", p.layout_label or "body")
            try:
                result = policy._saved[method](engine, docs)
            finally:
                if policy.scientific:
                    policy.scientific.restore_references(references)
            for paragraph, original, number in preserved:
                paragraph.pdf_paragraph_composition = original.pdf_paragraph_composition
                paragraph.unicode, paragraph.pdf_style = original.unicode, original.pdf_style
                paragraph.box = original.box
                policy.warnings.append(f"原始第 {number + 1} 页：保留公式上下标 {original.unicode}，不按普通文字翻译或缩小。")
            if translator:
                from linguafloat.document_scientific import translate_lone_connectives
                for page in docs.page:
                    if count := translate_lone_connectives(page, translator.job.target):
                        policy.geometry_repairs.append(dict(page=page.page_number+1, kind='lone_connectives', count=count))
            if translator and translator.job.target=='zh-Hans':
                from linguafloat.document_native_blocks import bind_adjacent_pages
                bind_adjacent_pages(docs.page,source_pairs,policy.failed_paragraphs)
            if translator and hasattr(translator, "graphic_context"):
                for page in docs.page:
                    for paragraph in page.pdf_paragraph:
                        if policy.pid(paragraph) not in policy.failed_paragraphs and policy.pid(paragraph) in source_pairs:
                            number, source, role = source_pairs[policy.pid(paragraph)]
                            translator.graphic_context.remember(number, source, paragraph.unicode or "", role)
            if translator and getattr(getattr(translator, 'job', None), 'workflow', '') == 'body':
                for identity, (number, source, role) in source_pairs.items():
                    pbox = bounds(policy.original_boxes.get(identity))
                    if pbox and len(source) >= 80 and role not in {'abandon', 'table', 'figure'}:
                        policy.review_trace[identity] = (number, pbox, role, source)
            return result

        def located(engine, paragraph, *args, batch=False, **kwargs):
            translator = policy.scientific.translator if policy.scientific else None
            previous = translator.location if translator else None
            paragraphs = paragraph.paragraphs if batch else [paragraph]
            previous_active = getattr(policy.active, "paragraphs", [])
            previous_batch = getattr(policy.active, "batch", False)
            policy.active.paragraphs, policy.active.batch = paragraphs, batch
            if not batch and policy.pid(paragraph) in policy.failed_paragraphs:
                policy.active.paragraphs = previous_active
                policy.active.batch = previous_batch
                return
            if translator:
                translator.location = "、".join(dict.fromkeys(locations.get(policy.pid(p), "段落 " + str(p.debug_id)) for p in paragraphs))
            try:
                return policy._saved["batch" if batch else "paragraph"](engine, paragraph, *args, **kwargs)
            finally:
                policy.active.paragraphs = previous_active
                policy.active.batch = previous_batch
                if translator:
                    translator.location = previous

        def repair_key(paragraph, ti, translator):
            return _validated_repair_key(translator, getattr(policy,'repair_source_digest',None),
                                         locations.get(policy.pid(paragraph)), ti)

        def valid(translate_input, text):
            from linguafloat.document_quantities import assess
            from linguafloat.document_scientific import (check_formula_tokens, added_ellipsis, order_approved,
                                                        missing_body_translation, missing_plural_identifiers, lost_elevated_comparison)
            from linguafloat.document_richtext import validate_styles, caption_brackets_match
            from linguafloat.document_terms import term_problem
            return (isinstance(text,str) and check_formula_tokens(translate_input, text, reordered=order_approved(
                            translate_input, text, getattr(getattr(policy.scientific,'translator',None),'store',None))) and validate_styles(translate_input, text)
                        and not added_ellipsis(translate_input.unicode, text)
                        and not term_problem(translate_input.unicode, text)
                        and not assess(translate_input.unicode,text)[0]
                        and caption_brackets_match(translate_input, text)
                        and not missing_plural_identifiers(translate_input.unicode,text)
                        and not (policy.scientific and policy.scientific.translator.job.target=='zh-Hans'
                                 and lost_elevated_comparison(translate_input.unicode,text))
                        and not (policy.scientific and missing_body_translation(translate_input.unicode, text,
                            policy.scientific.translator.job.target)))
        def post_translate_impl(engine, paragraph, tracker, translate_input, translated_text):
            from linguafloat.document_scientific import bind_phase_adjective
            from linguafloat.document_terms import unify_terms
            if isinstance(translated_text,str):
                translated_text=unify_terms(translate_input.unicode,translated_text)
            from linguafloat.document_richtext import lift_formulas_from_styles
            translated_text=lift_formulas_from_styles(translate_input,translated_text)
            translated_text=bind_phase_adjective(translate_input,translated_text)
            from linguafloat.document_scientific import translate_formula_segments, attach_measurement_nucleus, restore_percentage_continuations
            translator = policy.scientific.translator if policy.scientific else None
            translated_text=attach_measurement_nucleus(translate_input,translated_text)
            translated_text=restore_percentage_continuations(translate_input,translated_text)
            if not valid(translate_input,translated_text):
                if policy.scientific:
                    # A reply with damaged anchors must never remain a success
                    # cache entry, even if the separate repair request succeeds.
                    for rejected_key in policy.request_keys.get(policy.pid(paragraph), ()):
                        policy.scientific.translator.store.discard(rejected_key)
                if policy.scientific:
                    previous = translator.location
                    translator.location = locations.get(policy.pid(paragraph), "段落 " + str(paragraph.debug_id))
                    try:
                        translated_text = translate_formula_segments(translate_input, translator)
                        translated_text = unify_terms(translate_input.unicode,translated_text)
                        translated_text = lift_formulas_from_styles(translate_input,translated_text)
                        translated_text = bind_phase_adjective(translate_input,translated_text)
                        translated_text = attach_measurement_nucleus(translate_input,translated_text)
                    finally:
                        translator.location = previous
                if not valid(translate_input,translated_text):
                    from linguafloat.document_quantities import assess
                    if isinstance(translated_text,str) and (why := assess(translate_input.unicode,translated_text)[0]):
                        raise DocumentError(f'[数值校验失败] {why}，已保留原文。')
                    error = DocumentError(f"[公式/样式校验失败] 段落 {paragraph.debug_id}：补译后仍有公式、格式标记或图注括号归属变化，已保留原文。")
                    raise error
            result = policy._saved["post_translate"](engine, paragraph, tracker, translate_input, translated_text)
            from linguafloat.document_quantities import assess
            if result and (review := assess(translate_input.unicode,translated_text)[1]):
                policy.warnings.append(f'{locations.get(policy.pid(paragraph), "段落")}：{review}')
            from linguafloat.document_richtext import remap_unchanged_prose
            remap_unchanged_prose(paragraph, translate_input, translated_text)
            # A sibling may invalidate the shared raw batch response later.
            # Preserve each successfully parsed member under its own key.
            if result and translator and not translator.job.relayout_only:
                key=repair_key(paragraph,translate_input,translator)
                if key:
                    translator.store.put(key,translated_text)
            return result

        def recover(paragraph, error, stage):
            try:
                policy.retain_error(paragraph, error, stage)
            except Exception as fatal:
                policy.translation_failures.append(fatal)
                raise

        def pre_translate(engine, paragraph, tracker, *args, **kwargs):
            try:
                text,ti=policy._saved["pre_translate"](engine, paragraph, tracker, *args, **kwargs)
                if text and _is_non_prose_formula_label(text):
                    return None, None
                tr=policy.scientific.translator if policy.scientific else None
                if text and tr:
                    key=repair_key(paragraph,ti,tr)
                    cached=tr.store.get(key) if key else None
                    if cached is not None:
                        if valid(ti,cached):
                            tracker.new_llm_translate_tracker().set_output(cached)
                            if post_translate_impl(engine,paragraph,tracker,ti,cached):
                                with tr.lock:
                                    tr.hits+=1
                                    tr.usage()
                                return None,None
                        tr.store.discard(key)
                return text,ti
            except Cancelled:
                raise
            except Exception as error:
                recover(paragraph, error, "段落解析")
                return None, None

        def post_translate(engine, paragraph, *args, **kwargs):
            try:
                return post_translate_impl(engine, paragraph, *args, **kwargs)
            except Cancelled:
                raise
            except Exception as error:
                recover(paragraph, error, "翻译/公式校验")

        def typeset_paragraph(engine, paragraph, page, *args, **kwargs):
            if policy.pid(paragraph) in policy.failed_paragraphs:
                return
            curves, forms = len(page.pdf_curve), len(page.pdf_form)
            try:
                result=policy._saved["typeset_paragraph"](engine, paragraph, page, *args, **kwargs)
                # Sibling rows share their parent's paint order. Without unique
                # suborders the PDF writer interleaves their first glyphs, then their seconds.
                offset=policy.row_order_offsets.get(policy.pid(paragraph),0)
                if offset:
                    for part in paragraph.pdf_paragraph_composition:
                        if part.pdf_character and part.pdf_character.sub_render_order is not None:
                            part.pdf_character.sub_render_order+=offset
                return result
            except Cancelled:
                raise
            except Exception as error:
                del page.pdf_curve[curves:]
                del page.pdf_form[forms:]
                recover(paragraph, error, "排版")

        from linguafloat.document_babeldoc_patch import (
            BabelDocPatchTransaction, add_cmap_range_guards, add_diacritic_formula_guards,
        )
        from linguafloat.document_richtext import styled_translate_input
        from linguafloat.document_split_words import apply_split_word
        tx = BabelDocPatchTransaction()
        add_cmap_range_guards(tx)
        add_diacritic_formula_guards(tx)
        tx.add(LazyPassthroughInstruction, "__deepcopy__", _copy_passthrough_instruction, require_existing=False, description="Avoid recursion in deepcopy")
        tx.add(Typesetting, "typesetting_document", document)
        tx.add(Typesetting, "render_paragraph", typeset_paragraph)
        tx.add(TypesettingUnit, "relocate", relocate)
        tx.add(Typesetting, "_get_width_before_next_break_point", break_width)
        tx.add(Typesetting, "_find_optimal_scale_and_layout", lambda engine, *args, **kwargs: policy.find(engine, *args, **kwargs))
        tx.add(PDFCreater, "write", write)
        tx.add(FontMapper, "add_font", add_font)
        tx.add(Typesetting, "create_typesetting_units", create_units)
        tx.add(ILTranslator, "translate", lambda engine, docs: translated(engine, docs, "translate"))
        tx.add(ILTranslatorLLMOnly, "translate", lambda engine, docs: translated(engine, docs, "translate_llm"))
        tx.add(ILTranslator, "post_translate_paragraph", post_translate)
        tx.add(ILTranslator, "pre_translate_paragraph", pre_translate)
        tx.add(ILTranslator, "get_translate_input", lambda engine, paragraph, *a, **kw: apply_split_word(
            styled_translate_input(engine, paragraph, policy._saved["translate_input"], *a, **kw),
            policy.split_words.get(policy.pid(paragraph))))
        tx.add(ILTranslator, "translate_paragraph", lambda engine, paragraph, *a, **kw: located(engine, paragraph, *a, **kw))
        tx.add(ILTranslatorLLMOnly, "translate_paragraph", lambda engine, batch_paragraph, *a, **kw: located(engine, batch_paragraph, *a, batch=True, **kw))
        self._patch_tx = tx.apply()
        return self

    def __exit__(self, *_):
        if getattr(self, "_patch_tx", None) is not None:
            self._patch_tx.restore()
            self._patch_tx = None
        for attr in ("source_characters", "source_lines", "source_words", "source_subscripts",
                     "source_structures", "caption_words", "native_blocks", "_page_static_grids"):
            mapping = getattr(self, attr, None)
            if isinstance(mapping, dict):
                mapping.clear()
