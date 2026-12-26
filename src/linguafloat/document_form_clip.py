"""Exclude clipped Form glyphs and strictly off-page glyphs before segmentation."""
from collections import Counter
from contextlib import contextmanager
from functools import lru_cache
from math import isfinite


def _valid(box):
    return box and all(map(isfinite, box)) and box[0] < box[2] and box[1] < box[3]


def _bounds(box):
    if box is None:
        return None
    if isinstance(box, (tuple, list)) and len(box) == 4:
        return tuple(box)
    inner = getattr(box, 'box', box)
    return (inner.x, inner.y, inner.x2, inner.y2) if inner is not None else None


@lru_cache(maxsize=128)
def _clip_envelope(path, matrix):
    if len(matrix) != 6 or not all(map(isfinite, matrix)):
        return None
    a,b,c,d,e,f = matrix
    points = []
    for op,*args in path:
        if len(args) != {'m':2,'l':2,'h':0,'c':6,'v':4,'y':4}.get(op) or not all(map(isfinite,args)):
            return None
        for x,y in zip(args[::2],args[1::2]):
            points.append((a*x+c*y+e,b*x+d*y+f))
    if not points:
        return None
    xs,ys=zip(*points)
    return min(xs),min(ys),max(xs),max(ys)


def _apart(boxes, outer, margin=1.0):
    return _valid(outer) and (
        min(b[0] for b in boxes) > outer[2] + margin
        or max(b[2] for b in boxes) < outer[0] - margin
        or min(b[1] for b in boxes) > outer[3] + margin
        or max(b[3] for b in boxes) < outer[1] - margin
    )


def exclusion(glyph, form, clips):
    outer = _bounds(form)
    boxes = [_bounds(glyph.box), _bounds(getattr(glyph.visual_bbox, 'box', None))]
    if not _valid(outer) or not all(map(_valid, boxes)):
        return None
    # Keep near-edge ink. The path envelope is a superset of the
    # actual clip, also for holes, Beziers and rotated Forms.
    # 图框是硬裁剪边界：露在框内不足 0.3pt 的字实际看不见（常见于截图式裁图下方的旧图题）。
    if _apart(boxes, outer, margin=-.3):
        return 'form-bbox'
    if any(_apart(boxes, _clip_envelope(path, ctm)) for path,ctm,_ in clips):
        return 'path-bounds'
    return None


def offpage_exclusion(glyph, cropbox, *, margin=1.0):
    """Exclude page-level glyphs only when BOTH glyph box and visual bbox lie strictly outside cropbox."""
    outer = _bounds(cropbox)
    if not _valid(outer) or abs(outer[0]) > 1e-3 or abs(outer[1]) > 1e-3:
        return None
    boxes = [_bounds(glyph.box), _bounds(getattr(glyph.visual_bbox, 'box', None))]
    if not all(map(_valid, boxes)):
        return None
    if _apart(boxes, outer, margin=margin):
        return 'offpage-cropbox'
    return None


@contextmanager
def visible_form_characters(report):
    from babeldoc.format.pdf.document_il.frontend.il_creater_active import ActiveILCreater
    original = ActiveILCreater.project_native_char
    counts = Counter()
    offpage_counts = Counter()

    def project(sink, char):
        form = sink.xobj_map.get(char.xobj_id)
        chars = sink.current_page.pdf_character
        before = len(chars)
        original(sink, char)
        if len(chars) != before + 1 or getattr(char, 'render_mode', 0) != 0:
            return
        if form is None:
            if getattr(sink.current_page, 'rotation', 0) == 0:
                reason = offpage_exclusion(chars[-1], getattr(sink.current_page, 'cropbox', None))
                if reason:
                    chars.pop()
                    offpage_counts[sink.current_page.page_number, reason] += 1
            return
        reason = exclusion(chars[-1], form.box, getattr(char, 'clip_paths', ()))
        if reason:
            chars.pop()
            counts[sink.current_page.page_number, form.xobj_id, form.xref_id, reason] += 1
            return
        if getattr(sink.current_page, 'rotation', 0) == 0:
            reason = offpage_exclusion(chars[-1], getattr(sink.current_page, 'cropbox', None))
            if reason:
                chars.pop()
                offpage_counts[sink.current_page.page_number, reason] += 1

    ActiveILCreater.project_native_char = project
    try:
        yield
    finally:
        ActiveILCreater.project_native_char = original
        _clip_envelope.cache_clear()
        report.extend(dict(kind='clipped_form_glyphs',page=n+1,instance=i,xref=x,
                           evidence=r,count=k) for (n,i,x,r),k in counts.items())
        report.extend(dict(kind='offpage_glyphs',page=n+1,evidence=r,count=k)
                      for (n,r),k in offpage_counts.items())
