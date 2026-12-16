"""Cross-document layout invariants for pipeline passes and synthetic testing."""
from __future__ import annotations

import math


def box_tuple(obj) -> tuple[float, float, float, float] | None:
    box = getattr(obj, "box", obj)
    if box is None:
        return None
    coords = (getattr(box, "x", None), getattr(box, "y", None), getattr(box, "x2", None), getattr(box, "y2", None))
    if any(c is None for c in coords):
        return None
    return coords


def check_page_invariants(page, *, stage: str = "unknown", failed_ids=()) -> list[dict]:
    """Validate structural invariants on a BabelDOC IL page without mutating it.

    Checks:
    1. Every active paragraph box has finite coordinates with x <= x2 and y <= y2.
    2. No active paragraph with text runs has a degenerate negative-area box.
    """
    violations: list[dict] = []
    page_num = getattr(page, "page_number", 0) + 1
    for idx, para in enumerate(getattr(page, "pdf_paragraph", ()) or ()):
        if id(para) in failed_ids or getattr(para, "_lf_stable_id", None) in failed_ids:
            continue
        coords = box_tuple(para)
        if coords is None:
            continue
        x, y, x2, y2 = coords
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in coords):
            violations.append({
                "stage": stage,
                "page": page_num,
                "paragraph_index": idx,
                "rule": "non-finite-box",
                "box": coords,
            })
        elif x > x2 + 1e-3 or y > y2 + 1e-3:
            violations.append({
                "stage": stage,
                "page": page_num,
                "paragraph_index": idx,
                "rule": "inverted-box",
                "box": coords,
            })
    return violations
