"""把被分栏、分页或插图切断的句子并回一段，让每次翻译拿到的都是完整句子。"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace

from .document_scan_ir import ScanBlock, ScanPageIR
from .document_scan_layout import join_ocr_lines

_TOKEN = re.compile(r"\[MATH_(\d{3,})\]")
_FINAL = re.compile(r"""[.!?:;]["'”’)\]]*$""")
_STOP = re.compile(r"""[.!?]["'”’)\]]*(?=\s+["“(\[]?[A-Z\[]|$)""")
# 这些词后面的句点不是句末；单个大写字母是人名缩写。
_ABBREVIATED = re.compile(
    r"(?:\b(?:al|[Ff]igs?|[Ee]qs?|[Ss]ecs?|[Rr]efs?|[Cc]h|[Vv]ols?|[Nn]os?|pp?|cf|vs|etc|e\.g|i\.e|[Dd]r|[Pp]rof|St|ca|approx)"
    r"|\b[A-Z])\.$")
# 句子不可能停在这些词上。
_DANGLING = re.compile(
    r"(?:\b(?:a|an|the|of|in|on|at|by|to|for|from|with|and|or|but|that|which|is|are|was|were|be|as|than|into|over|"
    r"under|between|along|toward|towards|through|when|where|whose|their|its|this|these|have|has|had|not|may|can|will|would)|[,\-\u00ad])$")
_LEADING = re.compile(r"[a-z\[(α-ω]")
_FLOATING = {"figure", "table", "table_plate", "caption", "footnote", "header_footer"}


@dataclass(frozen=True)
class _Move:
    """first 段与 second 段之间要搬动的文字；back 为后段开头并入前段，否则为前段结尾并入后段。"""
    first: str
    second: str
    back: bool
    cut: int


def _stops(text):
    """句末位置（含收尾的引号和括号）。"""
    return [m.end() for m in _STOP.finditer(text) if not _ABBREVIATED.search(text[:m.start()+1]) or m.end() == len(text)]


def _flowing(ir):
    # 只有数字的是页码，不是正文。
    return [b for b in ir.blocks if b.kind not in _FLOATING
            and not (b.kind == "paragraph" and re.fullmatch(r"[\d\s.]+", b.source_text))]


def _plan(first: ScanBlock, second: ScanBlock):
    a, b = first.source_text.rstrip(), second.source_text.lstrip()
    if (first.kind != "paragraph" or second.kind != "paragraph" or first.preserved or second.preserved
            or len(a) < 40 or _FINAL.search(a) or not (_LEADING.match(b) or _DANGLING.search(a))):
        return None
    heads = _stops(b)
    if heads:
        return _Move(first.id, second.id, True, heads[0])
    tails = [cut for cut in _stops(a) if cut < len(a)]
    return _Move(first.id, second.id, False, tails[-1]) if tails else None


def _take(block, maths, start, stop):
    """取出一段文字及其中的式子。"""
    text = block.source_text[start:stop].strip()
    ids = {m[0] for m in _TOKEN.finditer(text)}
    return text, [m for m in maths if m.id in ids]


def _renumber(text, maths, first):
    """跨页搬动时改用目标页没有用过的编号。"""
    fresh = {m.id: f"[MATH_{first+i:03d}]" for i, m in enumerate(maths)}
    return _TOKEN.sub(lambda m: fresh.get(m[0], m[0]), text), [replace(m, id=fresh[m.id]) for m in maths]


def _highest(ir):
    return max((int(_TOKEN.fullmatch(m.id)[1]) for b in ir.blocks for m in b.inline_maths if _TOKEN.fullmatch(m.id)),
               default=0)


def _grown(block, text, maths, *, front):
    pair = [{"text": text}, {"text": block.source_text}]
    joined = join_ocr_lines(pair if front else pair[::-1])
    return replace(block, source_text=joined, inline_maths=[*block.inline_maths, *maths],
                   evidence={**block.evidence, "sentence_joined": True})


def _shrunk(block, start, stop):
    text, maths = _take(block, block.inline_maths, start, stop)
    return replace(block, source_text=text, inline_maths=maths, evidence={**block.evidence, "sentence_joined": True})


_LABELLED = re.compile(r"\s*(?:[IVXLCDM]{1,5}|[A-Z]|\d{1,2}(?:\.\d{1,2})*)[.)]\s+\S")


def _same_piece(first: ScanBlock, second: ScanBlock):
    """同栏上下紧邻的两块是否原是一块：分成几行的编号标题，或在句子中间切开的段落。"""
    a, b = first.source_text.strip(), second.source_text.strip()
    size = max(first.font_size_pt or 0, 6)
    gap = second.box[1]-first.box[3]
    if (first.kind != second.kind or first.column_index != second.column_index or first.preserved or second.preserved
            or not a or not b or not -size*1.6 <= gap <= size*1.2):
        return False
    if first.kind == "heading":
        return bool(_LABELLED.match(a) and not _LABELLED.match(b) and not re.search(r"[.!?]$", a)
                    and abs(first.box[0]-second.box[0]) < size*1.5 and first.box[3]-first.box[1] < size*3.2
                    and second.box[3]-second.box[1] < size*2 and a.isupper() == b.isupper())
    return (first.kind == "paragraph" and len(a) >= 40 and not _FINAL.search(a) and bool(re.match(r"[a-z]{2}", b))
            and min(first.box[2], second.box[2])-max(first.box[0], second.box[0]) > size*3)


def _merge_pieces(ir: ScanPageIR) -> ScanPageIR:
    blocks = []
    for block in ir.blocks:
        if blocks and _same_piece(blocks[-1], block):
            first = blocks[-1]
            box = (min(first.box[0], block.box[0]), min(first.box[1], block.box[1]),
                   max(first.box[2], block.box[2]), max(first.box[3], block.box[3]))
            blocks[-1] = replace(_grown(first, block.source_text, block.inline_maths, front=False), box=box)
        else:
            blocks.append(block)
    return ir if len(blocks) == len(ir.blocks) else replace(ir, blocks=blocks)


def join_within_page(ir: ScanPageIR) -> ScanPageIR:
    """同一页内：换栏或被插图隔开的上下两段；先并回被切成两块的标题和段落。"""
    ir = _merge_pieces(ir)
    blocks = {b.id: b for b in ir.blocks}
    order = {b.id: i for i, b in enumerate(ir.blocks)}
    flow = [b.id for b in _flowing(ir)]
    for a, b in zip(flow, flow[1:]):
        first, second = blocks[a], blocks[b]
        if first.column_index == second.column_index and order[b] == order[a]+1:
            continue
        move = _plan(first, second)
        if move is None:
            continue
        source, start, stop = (second, 0, move.cut) if move.back else (first, move.cut, None)
        if move.back:
            start = 0
            stop = move.cut + len(second.source_text)-len(second.source_text.lstrip())
        text, maths = _take(source, source.inline_maths, start, stop)
        if move.back:
            blocks[a], blocks[b] = _grown(first, text, maths, front=False), _shrunk(second, stop, None)
        else:
            blocks[a], blocks[b] = _shrunk(first, 0, move.cut), _grown(second, text, maths, front=True)
    return replace(ir, blocks=[blocks[b.id] for b in ir.blocks if blocks[b.id].source_text.strip()
                               or not b.source_text.strip()])


def _across(previous, following):
    if previous is None or following is None:
        return None
    a, b = _flowing(previous), _flowing(following)
    return _plan(a[-1], b[0]) if a and b else None


def join_across_pages(previous: ScanPageIR | None, ir: ScanPageIR, following: ScanPageIR | None, *,
                      borrow_before: bool = False, borrow_after: bool = False) -> ScanPageIR:
    """只改本页；相邻两页各自按同一份计划处理，文字既不重复也不丢失。

    borrow_* 表示那一页不在本次翻译范围内：只借来半句补全本页，本页文字不移走。
    """
    before, after = _across(previous, ir), _across(ir, following)
    blocks = {b.id: b for b in ir.blocks}
    # 先处理段尾，再处理段首：两处可能是同一段，段首的位置不受段尾影响，反之则会。
    if after and borrow_after and not after.back:
        after = None
    if before and borrow_before:
        first = next(b for b in previous.blocks if b.id == before.first)
        cuts = [cut for cut in _stops(first.source_text.rstrip()) if cut < len(first.source_text.rstrip())]
        before = _Move(before.first, before.second, False, cuts[-1]) if cuts else None
    fresh = _highest(ir)+1
    skipped = 0
    if before and before.back:
        block = blocks[before.second]
        skipped = before.cut + len(block.source_text)-len(block.source_text.lstrip())
    if after:
        block = blocks[after.first]
        if after.back:
            source = next(b for b in following.blocks if b.id == after.second)
            lead = len(source.source_text)-len(source.source_text.lstrip())
            text, maths = _renumber(*_take(source, source.inline_maths, 0, lead+after.cut), fresh)
            fresh += len(maths)
            blocks[after.first] = _grown(block, text, maths, front=False)
        else:
            blocks[after.first] = _shrunk(block, 0, after.cut)
    if before:
        block = blocks[before.second]
        if before.back:
            blocks[before.second] = _shrunk(block, skipped, None)
        else:
            source = next(b for b in previous.blocks if b.id == before.first)
            text, maths = _renumber(*_take(source, source.inline_maths, before.cut, None), fresh)
            blocks[before.second] = _grown(block, text, maths, front=True)
    return replace(ir, blocks=[blocks[b.id] for b in ir.blocks if blocks[b.id].source_text.strip()
                               or not b.source_text.strip()])
