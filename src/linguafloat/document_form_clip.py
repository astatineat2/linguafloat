"""Exclude clipped Form glyphs from BabelDOC's source IL, before segmentation."""
from collections import Counter
from contextlib import contextmanager
from functools import lru_cache
from math import isfinite


def _valid(box):
    return box and all(map(isfinite, box)) and box[0] < box[2] and box[1] < box[3]


def _bounds(box):
    return (box.x, box.y, box.x2, box.y2) if box else None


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


def exclusion(glyph, form, clips):
    outer = _bounds(form)
    boxes = [_bounds(glyph.box), _bounds(getattr(glyph.visual_bbox, 'box', None))]
    if not _valid(outer) or not all(map(_valid, boxes)):
        return None
    # Keep touching and near-edge ink. The path envelope is a superset of the
    # actual clip, also for holes, Beziers and rotated Forms.
    def apart(r):
        return _valid(r) and (min(b[0] for b in boxes)>r[2]+1 or max(b[2] for b in boxes)<r[0]-1
                       or min(b[1] for b in boxes)>r[3]+1 or max(b[3] for b in boxes)<r[1]-1)
    if apart(outer):
        return 'form-bbox'
    if any(apart(_clip_envelope(path, ctm)) for path,ctm,_ in clips):
        return 'path-bounds'
    return None


@contextmanager
def visible_form_characters(report):
    from babeldoc.format.pdf.document_il.frontend.il_creater_active import ActiveILCreater
    original = ActiveILCreater.project_native_char
    counts = Counter()

    def project(sink, char):
        form = sink.xobj_map.get(char.xobj_id)
        chars = sink.current_page.pdf_character
        before = len(chars)
        original(sink, char)
        if (form is None or len(chars) != before+1 or getattr(char,'render_mode',0)!=0):
            return
        reason = exclusion(chars[-1], form.box, getattr(char, 'clip_paths', ()))
        if reason:
            chars.pop()
            counts[sink.current_page.page_number, form.xobj_id, form.xref_id, reason] += 1

    ActiveILCreater.project_native_char = project
    try:
        yield
    finally:
        ActiveILCreater.project_native_char = original
        _clip_envelope.cache_clear()
        report.extend(dict(kind='clipped_form_glyphs',page=n+1,instance=i,xref=x,
                           evidence=r,count=k) for (n,i,x,r),k in counts.items())
