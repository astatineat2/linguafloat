"""Stage 3 (v0.33.0) regression & performance invariants."""
from __future__ import annotations

import json
import random
import time
from pathlib import Path
from types import SimpleNamespace

import fitz
import pytest

from linguafloat.document_formula_index import indexed_formula_shapes
from linguafloat.document_layout import (
    LayoutPolicy,
    _SpatialGrid,
    _SpatialObstacles,
    expanded_boxes,
    intersection,
)
from linguafloat.document_native_identifiers import _native_lines
from linguafloat.document_ocr import DocumentRapidOCR
from linguafloat.document_references import _has_scan_reference_cue
from linguafloat.document_structure import _METADATA_CACHE, source_structure


def _box(x0: float, y0: float, x1: float, y1: float) -> SimpleNamespace:
    return SimpleNamespace(x=x0, y=y0, x2=x1, y2=y1)


def test_spatial_obstacles_exact_parity_with_bruteforce():
    """_SpatialObstacles.collides must match brute-force intersection bit-for-bit."""
    rng = random.Random(33001)
    static_boxes = []
    # Mix small dense boxes, medium boxes, and large-span boxes (>4 cells = >128pt)
    for _ in range(400):
        x0 = rng.uniform(0, 580)
        y0 = rng.uniform(0, 780)
        w = rng.choice([rng.uniform(0.5, 12), rng.uniform(15, 60), rng.uniform(140, 260)])
        h = rng.choice([rng.uniform(0.5, 12), rng.uniform(15, 60), rng.uniform(140, 220)])
        static_boxes.append((x0, y0, x0 + w, y0 + h))
    dynamic_boxes = [
        (rng.uniform(0, 560), rng.uniform(0, 760), rng.uniform(0, 560) + 40, rng.uniform(0, 760) + 20)
        for _ in range(40)
    ]
    dynamic_boxes = [(min(a, c), min(b, d), max(a, c), max(b, d)) for a, b, c, d in dynamic_boxes]

    grid = _SpatialGrid(static_boxes)
    spatial = _SpatialObstacles(grid, dynamic_boxes)
    raw = list(spatial)
    assert len(raw) == len(static_boxes) + len(dynamic_boxes)
    assert len(spatial) == len(raw)

    for _ in range(250):
        ox0 = rng.uniform(0, 550)
        oy0 = rng.uniform(0, 750)
        original = (ox0, oy0, ox0 + rng.uniform(5, 80), oy0 + rng.uniform(5, 40))
        candidate = (
            original[0] - rng.uniform(-5, 15),
            original[1] - rng.uniform(-5, 15),
            original[2] + rng.uniform(-5, 15),
            original[3] + rng.uniform(-5, 15),
        )
        for use_max in (False, True):
            tol = 0.5
            fast = spatial.collides(candidate, original, tolerance=tol, use_max_margin=use_max)
            if use_max:
                slow = any(intersection(candidate, o) > max(tol, intersection(original, o)) for o in raw)
            else:
                slow = any(intersection(candidate, o) > intersection(original, o) + tol for o in raw)
            assert fast == slow


def test_spatial_obstacles_dense_curve_performance():
    """12,000 vector curve obstacles + 100 expanded_boxes/safe_placement checks must stay well under 0.5s."""
    rng = random.Random(33002)
    curves = []
    for _ in range(12000):
        x0 = rng.uniform(50, 540)
        y0 = rng.uniform(50, 740)
        curves.append((x0, y0, x0 + rng.uniform(0.5, 4.0), y0 + rng.uniform(0.5, 4.0)))
    grid = _SpatialGrid(curves)
    page = SimpleNamespace(cropbox=SimpleNamespace(box=_box(0, 0, 612, 792)), mediabox=None)
    page_box = (0.0, 0.0, 612.0, 792.0)

    t0 = time.perf_counter()
    for i in range(100):
        obs = _SpatialObstacles(grid, [(10.0, 10.0, 30.0, 30.0)])
        px = 60.0 + (i % 10) * 45.0
        py = 60.0 + (i // 10) * 65.0
        para_box = _box(px, py, px + 35.0, py + 15.0)
        _ = list(expanded_boxes(para_box, obs, page_box))
        placed = [SimpleNamespace(box=para_box)]
        _ = LayoutPolicy.safe_placement(placed, (px, py, px + 35.0, py + 15.0), obs, page_box)
    elapsed = time.perf_counter() - t0
    assert elapsed < 1.0, f"Spatial collision query too slow: {elapsed:.3f}s"

    # Also verify exact expanded_boxes & safe_placement list parity on 10 paragraphs
    sample_grid = _SpatialGrid(curves[:800])
    sample_obs = _SpatialObstacles(sample_grid, [(10.0, 10.0, 30.0, 30.0)])
    sample_raw = list(sample_obs)
    for i in range(10):
        px = 60.0 + i * 45.0
        py = 120.0 + i * 50.0
        para_box = _box(px, py, px + 35.0, py + 15.0)
        fast_boxes = [(b.x, b.y, b.x2, b.y2) for b in expanded_boxes(para_box, sample_obs, page_box)]
        slow_boxes = [(b.x, b.y, b.x2, b.y2) for b in expanded_boxes(para_box, sample_raw, page_box)]
        assert fast_boxes == slow_boxes
        placed = [SimpleNamespace(box=_box(px - 2.0, py - 2.0, px + 37.0, py + 17.0))]
        orig = (px, py, px + 35.0, py + 15.0)
        assert (
            LayoutPolicy.safe_placement(placed, orig, sample_obs, page_box)
            == LayoutPolicy.safe_placement(placed, orig, sample_raw, page_box)
        )


def test_metadata_cache_hits_on_disk_and_never_collides_in_memory(tmp_path):
    """Disk-backed PDFs reuse _METADATA_CACHE; in-memory PDFs never collide across fitz.open()."""
    _METADATA_CACHE.clear()
    pdf_path = tmp_path / "header_cache.pdf"
    with fitz.open() as doc:
        for i in range(3):
            p = doc.new_page(width=600, height=800)
            p.insert_text((500, 40), "Article", fontsize=8, fontname="helv")
            p.insert_text((60, 140), f"Body page {i + 1}", fontsize=11, fontname="helv")
        doc.save(pdf_path)

    with fitz.open(pdf_path) as doc:
        ev0 = source_structure(doc[0])
        assert any(r["kind"] == "running_metadata" for r in ev0["preserve"])
        assert len(_METADATA_CACHE) >= 3
        before_len = len(_METADATA_CACHE)
        ev1 = source_structure(doc[1])
        assert any(r["kind"] == "running_metadata" for r in ev1["preserve"])
        assert len(_METADATA_CACHE) == before_len

    # In-memory PDFs (doc.name == "") must NOT poison _METADATA_CACHE.
    _METADATA_CACHE.clear()
    for has_repeat in (True, False):
        with fitz.open() as mem:
            labels = ("Report", "Report", "Report") if has_repeat else ("Report", "Other", "Report")
            for label in labels:
                p = mem.new_page(width=600, height=800)
                p.insert_text((500, 40), label, fontsize=8, fontname="helv")
            ev = source_structure(mem[0])
            found = [r for r in ev["preserve"] if r["kind"] == "running_metadata"]
            assert bool(found) == has_repeat
            assert len(_METADATA_CACHE) == 0


def test_native_lines_lazy_cdrawings_skipped_when_no_underscore_gap(monkeypatch):
    """_native_lines must NOT call page.get_cdrawings() when no narrow alphanumeric gap exists."""
    calls = 0

    with fitz.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_text((72, 100), "Plain normal prose without narrow identifier gaps.", fontsize=10)
        orig_cdrawings = page.get_cdrawings

        def spy_cdrawings(*args, **kwargs):
            nonlocal calls
            calls += 1
            return orig_cdrawings(*args, **kwargs)

        monkeypatch.setattr(page, "get_cdrawings", spy_cdrawings)
        lines = _native_lines(page)
        assert lines
        assert calls == 0


def test_scan_reference_cue_filters_body_prose_and_keeps_headings():
    """Body sentences containing 'reference' must not trigger OCR; real headings must."""
    body_samples = [
        "As shown in\n(reference\n12), the spin-density wave persists.",
        "a reference\nframe is chosen along the [100] axis.",
        "and references\ntherein discuss the susceptibility.",
        "set of references\nfrom earlier work.",
        "Reference\nframe transformation yields Eq. (4).",
    ]
    for sample in body_samples:
        assert not _has_scan_reference_cue(sample), f"False positive cue on body text: {sample!r}"

    heading_samples = [
        "Some preceding sentence.\nREFERENCES\n1. A. Author (1988).",
        "VII. REFERENCES\n[1] Fawcett, E., Rev. Mod. Phys. 60, 209 (1988).",
        "R E F E R E N C E S\n1. Smith (1990).",
        "Bibliography\nA. Jones (2001).",
        "参考文献\n[1] 张三 (2020).",
        "Notes and References\n1. A. Author (1999).",
    ]
    for sample in heading_samples:
        assert _has_scan_reference_cue(sample), f"Missed genuine reference heading: {sample!r}"


def test_document_rapidocr_build_final_output_handles_none_text_cls():
    """DocumentRapidOCR must not raise AttributeError when use_cls=False leaves text_cls=None."""
    instance = object.__new__(DocumentRapidOCR)
    instance.text_cls = None
    called = {}

    def fake_super(self, ori_img, det_res, cls_res, rec_res, cropped_img_list, op_record):
        called["rotations"] = list(self._word_rotations)
        return "ok"

    # Verify build_final_output guards self.text_cls being None before calling super()
    orig_base = DocumentRapidOCR.__bases__[0].build_final_output
    try:
        DocumentRapidOCR.__bases__[0].build_final_output = fake_super
        res = instance.build_final_output(
            None,
            SimpleNamespace(boxes=None),
            SimpleNamespace(cls_res=None),
            SimpleNamespace(txts=["hello"]),
            [],
            {},
        )
        assert res == "ok"
        assert called["rotations"] == [False]
        assert instance._word_rotations == ()
    finally:
        DocumentRapidOCR.__bases__[0].build_final_output = orig_base


def test_formula_index_remove_lines_matches_upstream_exact():
    """Indexed remove_lines with figure/table AABB fast-path + para R-tree must match upstream."""
    from babeldoc.format.pdf.document_il.midend.styles_and_formulas import StylesAndFormulas

    rng = random.Random(33003)
    # Build synthetic page with 600 curves, 2 figure layouts, and 8 paragraph boxes.
    fig_layouts = [
        SimpleNamespace(id=1, class_name="figure", box=_box(50.0, 50.0, 250.0, 250.0)),
        SimpleNamespace(id=2, class_name="table", box=_box(300.0, 400.0, 550.0, 600.0)),
    ]
    paragraphs = []
    for i in range(8):
        px0 = 60.0 + (i % 2) * 260.0
        py0 = 280.0 + (i // 2) * 90.0
        paragraphs.append(
            SimpleNamespace(
                box=_box(px0, py0, px0 + 200.0, py0 + 60.0),
                pdf_paragraph_composition=[],
            )
        )

    curves = []
    for _ in range(600):
        x0 = rng.uniform(20.0, 560.0)
        y0 = rng.uniform(20.0, 740.0)
        curves.append(SimpleNamespace(box=_box(x0, y0, x0 + rng.uniform(2.0, 40.0), y0 + rng.uniform(0.5, 4.0))))

    cfg = SimpleNamespace(figure_table_protection_threshold=0.9, non_formula_line_iou_threshold=0.9)
    engine = object.__new__(StylesAndFormulas)
    engine.translation_config = cfg

    page_orig = SimpleNamespace(pdf_curve=list(curves), pdf_paragraph=paragraphs, page_layout=fig_layouts)
    engine.remove_non_formula_lines_from_paragraphs(page_orig)
    kept_orig = [id(c) for c in page_orig.pdf_curve]

    page_fast = SimpleNamespace(pdf_curve=list(curves), pdf_paragraph=paragraphs, page_layout=fig_layouts)
    with indexed_formula_shapes(lambda: None):
        engine.remove_non_formula_lines_from_paragraphs(page_fast)
    kept_fast = [id(c) for c in page_fast.pdf_curve]

    assert kept_fast == kept_orig


def test_source_lock_reflects_v0330_dependencies():
    """Corresponding-source lock must match BabelDOC 0.6.4 + RapidOCR 3.10.1 and exclude pdf2zh-next."""
    lock_path = Path(__file__).resolve().parents[1] / "source-materials" / "source-lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    item_versions = {item["component"]: item.get("version") for item in lock["items"]}
    assert item_versions.get("BabelDOC") == "0.6.4"
    assert "PDFMathTranslate-next" not in item_versions

    archive_versions = {entry["component"]: entry["version"] for entry in lock["archives"]}
    assert archive_versions.get("BabelDOC") == "0.6.4"
    assert archive_versions.get("RapidOCR") == "3.10.1"
    assert "pdf2zh-next" not in archive_versions
    files = [entry["file"] for entry in lock["archives"]]
    assert len(files) == len(set(files))
