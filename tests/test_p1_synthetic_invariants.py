"""Batch 3 (P1): Transactional monkey-patch contract tests & synthetic PDF layout invariants."""
from __future__ import annotations

import random
from types import SimpleNamespace
import pymupdf as fitz
import pytest

from linguafloat.document_babeldoc_patch import BabelDocPatchTransaction
from linguafloat.document_layout import expanded_boxes, font_scales, intersection, keep_email_units_together
from linguafloat.document_pipeline_invariants import check_page_invariants
from linguafloat.document_references import is_heading, reference_boxes


def test_patch_transaction_rolls_back_atomically_on_missing_contract():
    class Target:
        def foo(self):
            return "orig_foo"

        def bar(self):
            return "orig_bar"

    tx = BabelDocPatchTransaction()
    tx.add(Target, "foo", lambda self: "patched_foo")
    tx.add(Target, "nonexistent_method", lambda self: "boom", require_existing=True)

    with pytest.raises(AttributeError, match="BabelDOC contract broken"):
        tx.apply()

    # foo MUST be rolled back to its original implementation
    assert Target().foo() == "orig_foo"


def test_patch_transaction_apply_and_reverse_restore():
    class Target:
        def foo(self):
            return "orig_foo"

    tx = BabelDocPatchTransaction()
    tx.add(Target, "foo", lambda self: "patched_foo")
    tx.add(Target, "__custom_temp__", 42, require_existing=False)

    with tx:
        assert Target().foo() == "patched_foo"
        assert Target.__custom_temp__ == 42

    assert Target().foo() == "orig_foo"
    assert not hasattr(Target, "__custom_temp__")


def test_synthetic_expanded_boxes_never_intrude_on_obstacles():
    rng = random.Random(20261215)
    page_box = (0.0, 0.0, 612.0, 792.0)
    for _ in range(40):
        x0 = rng.uniform(36, 260)
        y0 = rng.uniform(80, 650)
        box = SimpleNamespace(x=x0, y=y0, x2=x0 + rng.uniform(80, 180), y2=y0 + rng.uniform(20, 60))
        obstacles = [
            (box.x2 + rng.uniform(1, 10), box.y, box.x2 + 60, box.y2),
            (box.x, box.y - rng.uniform(2, 12) - 20, box.x2, box.y - rng.uniform(2, 12)),
        ]
        orig = (box.x, box.y, box.x2, box.y2)
        for cand in expanded_boxes(box, obstacles, page_box):
            c = (cand.x, cand.y, cand.x2, cand.y2)
            assert c[0] <= c[2] and c[1] <= c[3]
            for obs in obstacles:
                assert intersection(c, obs) <= intersection(orig, obs) + 0.02


def test_font_scales_never_shrink_below_6pt_floor():
    for base_size in (5.0, 6.0, 8.0, 10.0, 12.0, 18.0):
        scales = list(font_scales(base_size))
        assert scales[0] == 1.0
        for s in scales:
            if base_size >= 6.0:
                assert base_size * s >= 6.0 - 1e-4
            else:
                assert s == 1.0


def test_email_units_never_allow_internal_line_breaks():
    text = "Contact author.name@physics-inst.edu for data."
    units = [SimpleNamespace(try_get_unicode=lambda ch=ch: ch, can_break_line_cache=True) for ch in text]
    found = keep_email_units_together(units)
    assert found == ["author.name@physics-inst.edu"]
    start = text.index("author.name@physics-inst.edu")
    end = start + len("author.name@physics-inst.edu")
    assert all(not u.can_break_line_cache for u in units[start:end])


def test_page_invariants_detect_corrupted_boxes_and_pass_valid_synthetic_pages():
    good_page = SimpleNamespace(
        page_number=0,
        pdf_paragraph=[
            SimpleNamespace(box=SimpleNamespace(x=40.0, y=500.0, x2=280.0, y2=700.0)),
            SimpleNamespace(box=SimpleNamespace(x=310.0, y=500.0, x2=560.0, y2=700.0)),
        ],
    )
    assert check_page_invariants(good_page, stage="test") == []

    bad_page = SimpleNamespace(
        page_number=1,
        pdf_paragraph=[
            SimpleNamespace(box=SimpleNamespace(x=200.0, y=100.0, x2=150.0, y2=200.0)),
            SimpleNamespace(box=SimpleNamespace(x=float("nan"), y=0.0, x2=100.0, y2=100.0)),
        ],
    )
    violations = check_page_invariants(bad_page, stage="split_columns")
    rules = {v["rule"] for v in violations}
    assert rules == {"inverted-box", "non-finite-box"}


def test_synthetic_two_column_pdf_heading_detection():
    with fitz.open() as doc:
        p = doc.new_page(width=612, height=792)
        p.insert_text((45, 70), "I. INTRODUCTION", fontsize=11)
        p.insert_text((45, 95), "Left column body prose with value 3.14.", fontsize=9.5)
        p.insert_text((320, 95), "Right column body prose continues here.", fontsize=9.5)
        p.insert_text((320, 420), "REFERENCES", fontsize=11)
        p.insert_text((320, 440), "[1] A. Smith, Phys. Rev. Lett. 96, 246601 (2006).", fontsize=8.5)
        text_lines = [line.strip() for line in p.get_text("text").splitlines() if line.strip()]
        assert any(is_heading(line) for line in text_lines)
        assert reference_boxes({}, 0) == []
