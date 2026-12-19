"""Cull impossible curve/form pairs before BabelDOC 0.6.2's exact scoring."""
from contextlib import contextmanager
from collections import defaultdict
from types import SimpleNamespace as NS


@contextmanager
def indexed_formula_shapes(checkpoint):
    from babeldoc.format.pdf.document_il.midend.styles_and_formulas import StylesAndFormulas as Stage
    from rtree.index import Index

    original = Stage.collect_contained_elements
    original_lines = Stage.remove_non_formula_lines_from_paragraphs

    def remove_lines(engine, page):
        if len(page.pdf_curve) < 512:
            return original_lines(engine, page)
        from babeldoc.format.pdf.document_il.utils.layout_helper import (
            build_layout_index, calculate_iou_for_boxes, get_paragraph_bounding_box,
            is_curve_in_figure_table_layout)
        cfg = engine.translation_config
        protect = getattr(cfg, 'figure_table_protection_threshold', .9)
        overlap = getattr(cfg, 'non_formula_line_iou_threshold', .9)
        boxes = [b for p in page.pdf_paragraph if (b := get_paragraph_bounding_box(p))]
        if not boxes:
            return
        layouts, labels = build_layout_index(page)
        fig_boxes = [
            (layout.box.x, layout.box.y, layout.box.x2, layout.box.y2)
            for layout in getattr(page, 'page_layout', ())
            if getattr(layout, 'class_name', None) in {'figure', 'table'} and getattr(layout, 'box', None)
        ]
        para_tree = Index()
        for bi, b in enumerate(boxes):
            if b.x <= b.x2 and b.y <= b.y2:
                para_tree.insert(bi, (b.x, b.y, b.x2, b.y2))
        kept = []
        try:
            for i, curve in enumerate(page.pdf_curve):
                if not i % 256:
                    checkpoint()
                cb = curve.box
                if not cb:
                    kept.append(curve)
                    continue
                cx0, cy0, cx1, cy1 = cb.x, cb.y, cb.x2, cb.y2
                # Fast-path O(1): strictly inside a figure/table layout box -> always keep.
                if fig_boxes and any(fx0 <= cx0 and fy0 <= cy0 and cx1 <= fx1 and cy1 <= fy1 for fx0, fy0, fx1, fy1 in fig_boxes):
                    kept.append(curve)
                    continue
                if cx0 <= cx1 and cy0 <= cy1:
                    hits = list(para_tree.intersection((cx0, cy0, cx1, cy1)))
                    if not hits:
                        kept.append(curve)
                        continue
                    if is_curve_in_figure_table_layout(curve, layouts, labels, protect):
                        kept.append(curve)
                        continue
                    if not any(calculate_iou_for_boxes(cb, boxes[h]) > overlap for h in hits):
                        kept.append(curve)
                elif (is_curve_in_figure_table_layout(curve, layouts, labels, protect)
                        or not any(calculate_iou_for_boxes(cb, b) > overlap for b in boxes)):
                    kept.append(curve)
            page.pdf_curve = kept
        finally:
            para_tree.close()
            layouts.close()

    def collect(engine, page):
        if len(page.pdf_curve) + len(page.pdf_form) < 512:
            return original(engine, page)
        forms = [(f.pdf_formula, p.xobj_id) for p in page.pdf_paragraph
                 for f in p.pdf_paragraph_composition if f.pdf_formula and f.pdf_formula.box]
        if not forms:
            return
        tree = Index()
        try:
            for i, (formula, _) in enumerate(forms):
                b = formula.box
                if b.x > b.x2 or b.y > b.y2:
                    return original(engine, page)
                tree.insert(i, (b.x-2, b.y-2, b.x2+2, b.y2+2))
            # Match small groups with upstream predicates and tie-breaking unchanged.
            pending = []
            remainders = {}
            for field in ('pdf_curve', 'pdf_form'):
                items = getattr(page, field)
                kept = []
                for start in range(0, len(items), 256):
                    checkpoint()
                    groups = defaultdict(list)
                    batch = items[start:start+256]
                    for idx, item in enumerate(batch):
                        b = item.box
                        if not b or b.x >= b.x2 or b.y >= b.y2:
                            continue
                        candidates = tuple(sorted(i for i in tree.intersection((b.x,b.y,b.x2,b.y2))
                                           if forms[i][1] is None or forms[i][1] == item.xobj_id))
                        if candidates:
                            groups[candidates].append(idx)
                    owners = {}
                    for ids, indices in groups.items():
                        view = NS(pdf_paragraph=[NS(xobj_id=forms[i][1],pdf_paragraph_composition=[NS(pdf_formula=forms[i][0])]) for i in ids], pdf_curve=[], pdf_form=[])
                        setattr(view, field, [batch[i] for i in indices])
                        _, curves, objects = engine._collect_element_formula_candidates(view)
                        assignments, _, _ = engine._resolve_assignment_conflicts(curves, objects)
                        for k, (cc, oo) in assignments.items():
                            for obj in cc or oo:
                                owners[id(obj)] = forms[ids[k]][0]
                    for obj in batch:
                        owner = owners.get(id(obj))
                        if owner is None:
                            kept.append(obj)
                        else:
                            pending.append((owner, field, obj))
                remainders[field] = kept
            for owner, field, obj in pending:
                getattr(owner, field).append(obj)
            for field, kept in remainders.items():
                setattr(page, field, kept)
        finally:
            tree.close()

    Stage.collect_contained_elements = collect
    Stage.remove_non_formula_lines_from_paragraphs = remove_lines
    try:
        yield
    finally:
        Stage.collect_contained_elements = original
        Stage.remove_non_formula_lines_from_paragraphs = original_lines
