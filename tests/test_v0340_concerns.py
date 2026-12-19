"""v0.34.0 regression tests covering all 3 disclosed Stage 3 concerns:
1. Fast lossless PDF content-stream tokenization & dead-path elision in curve projection.
2. Severely degraded scan OCR heading matching, tail citation-density fallback, and scanned continuation pages.
3. Long-document page-chunked translation, continuation remapping, and per-chunk memory release.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import fitz
import pytest

from linguafloat.document_fast_parse import (
    fast_pdf_parsing,
    fast_project_native_curve,
    fast_tokenize_operations,
)
from linguafloat.document_layout import LayoutPolicy
from linguafloat.document_pdf import chunk_page_numbers, merge_chunk_rendered_pdfs
from linguafloat.document_references import (
    _author_year_right_top,
    _has_scan_citation_density,
    _has_scan_reference_cue,
    _reference_continues,
)


def test_fast_tokenize_operations_exact_parity_with_babeldoc():
    """Hybrid C-regex tokenizer must match BabelDOC ContentStreamTokenizer bit-for-bit."""
    from babeldoc.format.pdf.new_parser.tokenizer import tokenize_operations

    # Build a >= 20 KiB stream mixing dense vector paths, /Names, comments,
    # literal strings with nested parens/escapes, hex strings, arrays, dicts,
    # booleans, and composite tokens.
    parts = [
        b"q 1 0 0 1 10.5 -20.25 cm % comment line\n",
        b"/GS1 gs 0.25 0.5 0.75 rg 0 0 1 RG 1.2 w\n",
        b"BT /F1 10 Tf (Hello \\(world\\) \\050ok\\)) Tj [<4142> -120 (CD)] TJ ET\n",
        b"/Marked << /MCID 7 /Flag true /NoneVal null >> BDC EMC\n",
    ]
    for i in range(650):
        x = i * 0.5
        parts.append(f"{x:.2f} {x + 1:.2f} m {x + 2:.2f} {x + 3:.2f} l {x:.2f} {x:.2f} 4 5 re S f*\n".encode())
    parts.append(b"100m 200l Q\n")
    stream = b"".join(parts)
    assert len(stream) >= 16384

    expected = tokenize_operations(stream)
    actual = fast_tokenize_operations(stream)
    assert actual == expected


def test_fast_project_native_curve_matches_curve_render_unit_output():
    """Dead-path elision in fast_project_native_curve must produce identical PDF bytes."""
    from babeldoc.format.pdf.document_il.backend.pdf_creater import BitStream, CurveRenderUnit
    from babeldoc.format.pdf.document_il.frontend.il_creater_active import ActiveILCreater

    class DummySink:
        enable_graphic_element_process = True

        def __init__(self):
            self.current_page = SimpleNamespace(pdf_curve=[])

        def create_graphic_state(self, instr, **kwargs):
            return SimpleNamespace(passthrough_per_char_instruction=instr)

    rect_curve = SimpleNamespace(
        bbox=(10.0, 20.0, 50.0, 40.0),
        ctm=(1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
        passthrough_instruction="0 0 0 RG",
        clip_paths=None,
        original_path=[("m", (10.0, 20.0)), ("l", (50.0, 20.0)), ("l", (50.0, 40.0)), ("h",)],
        raw_path=[("m", 10.0, 20.0), ("l", 50.0, 20.0), ("l", 50.0, 40.0), ("h",)],
        original_path_primitive=("re", (10.0, 20.0, 40.0, 20.0)),
        fill=True,
        stroke=True,
        evenodd=False,
        xobj_id=0,
        render_order=1,
    )
    poly_curve = SimpleNamespace(
        bbox=(1.0, 2.0, 9.0, 8.0),
        ctm=(1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
        passthrough_instruction="1 0 0 rg",
        clip_paths=None,
        original_path=[("m", (1.0, 2.0)), ("c", (2.0, 3.0), (4.0, 5.0), (9.0, 8.0))],
        raw_path=[("m", 1.0, 2.0), ("c", 2.0, 3.0, 4.0, 5.0, 9.0, 8.0)],
        original_path_primitive=None,
        fill=False,
        stroke=True,
        evenodd=False,
        xobj_id=0,
        render_order=2,
    )

    sink_orig = DummySink()
    sink_fast = DummySink()
    for curve in (rect_curve, poly_curve):
        ActiveILCreater.project_native_curve(sink_orig, curve)
        fast_project_native_curve(sink_fast, curve)

    assert len(sink_fast.current_page.pdf_curve) == 2
    # Dead pdf_path lists are elided (empty lists, safe for list(curve.pdf_path))
    assert sink_fast.current_page.pdf_curve[0].pdf_path == []
    assert sink_fast.current_page.pdf_curve[0].pdf_original_path == []
    assert sink_fast.current_page.pdf_curve[1].pdf_path == []
    assert list(sink_fast.current_page.pdf_curve[1].pdf_path) == []

    for c_orig, c_fast in zip(sink_orig.current_page.pdf_curve, sink_fast.current_page.pdf_curve):
        b_orig, b_fast = BitStream(), BitStream()
        CurveRenderUnit(c_orig, 20, 0).render(b_orig, None)
        CurveRenderUnit(c_fast, 20, 0).render(b_fast, None)
        assert b_fast.tobytes() == b_orig.tobytes()


def test_fast_pdf_parsing_context_manager_restores_hooks():
    """fast_pdf_parsing() must cleanly restore all patched BabelDOC targets on exit."""
    from babeldoc.format.pdf.document_il.frontend.il_creater_active import ActiveILCreater
    from babeldoc.format.pdf.new_parser import page_api, page_content_execution, tokenizer, xobject_content_execution

    before = (
        tokenizer.tokenize_operations,
        xobject_content_execution.tokenize_content_stream,
        page_content_execution.tokenize_content_stream,
        page_api.tokenize_content_stream,
        ActiveILCreater.project_native_curve,
    )
    with fast_pdf_parsing():
        assert tokenizer.tokenize_operations is fast_tokenize_operations
        assert xobject_content_execution.tokenize_content_stream is fast_tokenize_operations
        assert page_content_execution.tokenize_content_stream is fast_tokenize_operations
        assert page_api.tokenize_content_stream is fast_tokenize_operations
        assert ActiveILCreater.project_native_curve is fast_project_native_curve

    after = (
        tokenizer.tokenize_operations,
        xobject_content_execution.tokenize_content_stream,
        page_content_execution.tokenize_content_stream,
        page_api.tokenize_content_stream,
        ActiveILCreater.project_native_curve,
    )
    assert after == before


def test_scan_reference_cue_fuzzy_ocr_and_citation_density():
    """Degraded OCR headings must trigger verification; body prose must still be rejected."""
    for mangled in (
        "R3F3R3NC3S",
        "REFERENCFS",
        "REFRENCES",
        "VII. R3F3R3NC3S",
        "BIBL1OGRAPHY",
        "BIBLIOGRAPY",
        "W0RKS C1TED",
    ):
        assert _has_scan_reference_cue(f"Some line\n{mangled}\n1. Author (1990)."), f"Missed {mangled}"

    for body in (
        "Reference\nframe transformation",
        "(reference\n12) shows",
        "a reference\nto prior work",
        "and references\ntherein",
        "This section discusses reference models.",
    ):
        assert not _has_scan_reference_cue(body), f"False positive on {body!r}"

    dense_bib = "\n".join(
        f"Author{i}, A., 198{i}, Phys. Rev. B 3{i}, 10{i}." for i in range(7)
    )
    assert _has_scan_citation_density(dense_bib)
    assert not _has_scan_citation_density("Only one year (1988) in a normal paragraph.\nSecond line.")


def test_scanned_author_year_continuation_and_right_top_handle_zero_size():
    """Scanned OCR lines have size=0; continuation & right-column start must still detect citations."""
    def ocr_row(x0, y0, x1, y1, text, conf=0.99):
        return {
            "box": [x0, y0, x1, y1],
            "text": text,
            "size": 0,
            "horizontal": True,
            "confidence": conf,
        }

    lines = [
        ocr_row(52, 75, 290, 84, "Cywinski, R., and T. J. Hicks, 1986, J. Magn. Magn. Mater. 54, 999."),
        ocr_row(52, 95, 290, 104, "Davidson, J. B., S. A. Werner, and A. S. Arrott, 1973, Phys. Rev. B 7, 123."),
        ocr_row(316, 74, 420, 83, "B 24, 1312."),
        ocr_row(312, 85, 560, 94, "Fisher, B. E. A., 1972, J. Phys. F 2, 806."),
        ocr_row(312, 105, 560, 114, "Fletcher, R., 1985, Phys. Rev. B 31, 7580."),
    ]
    assert _reference_continues(lines, None, split=303.0, author_year=True, page=None, scanned=True)
    right_top = _author_year_right_top(lines, 303.0, lines[:2], scanned=True)
    assert right_top == 74

    prose = [
        ocr_row(52, 75, 290, 84, "In this appendix we derive the susceptibility tensor."),
        ocr_row(52, 95, 290, 104, "The integration contour is chosen along the real axis."),
        ocr_row(312, 85, 560, 94, "Substituting Eq. (12) yields the desired expression."),
        ocr_row(312, 105, 560, 114, "Further details are omitted for brevity."),
    ]
    assert not _reference_continues(prose, None, split=303.0, author_year=True, page=None, scanned=True)


def test_chunk_page_numbers_and_merge_chunk_rendered_pdfs(tmp_path):
    """Long docs split into chunks; merging preserves exact page ownership & remaps continuations."""
    assert chunk_page_numbers(list(range(25)), chunk_size=20, threshold=30) == [list(range(25))]
    assert chunk_page_numbers(list(range(48)), chunk_size=20, threshold=30) == [
        list(range(0, 20)),
        list(range(20, 40)),
        list(range(40, 48)),
    ]

    # Create a 5-page source PDF (pages 0..4), where chunk 0 renders [0, 1] + 1 continuation
    # and chunk 1 renders [3, 4] + 2 continuations, leaving page 2 untouched from source.
    src_path = tmp_path / "source.pdf"
    with fitz.open() as doc:
        for i in range(5):
            p = doc.new_page(width=400, height=500)
            p.insert_text((40, 60), f"SRC-PAGE-{i}", fontsize=12)
        doc.save(src_path)

    c0_path = tmp_path / "chunk0.pdf"
    with fitz.open(src_path) as doc:
        for i in (0, 1):
            doc[i].insert_text((40, 120), f"CHUNK0-PAGE-{i}", fontsize=12)
        cont = doc.new_page(width=400, height=500)
        cont.insert_text((40, 60), "CONT-FOR-P1", fontsize=12)
        doc.save(c0_path)

    c1_path = tmp_path / "chunk1.pdf"
    with fitz.open(src_path) as doc:
        for i in (3, 4):
            doc[i].insert_text((40, 120), f"CHUNK1-PAGE-{i}", fontsize=12)
        for label in ("CONT-FOR-P3-A", "CONT-FOR-P3-B"):
            cont = doc.new_page(width=400, height=500)
            cont.insert_text((40, 60), label, fontsize=12)
        doc.save(c1_path)

    continuation_indices: dict[int, list[int]] = defaultdict(list)
    continuation_indices[1] = [5]
    continuation_indices[3] = [5, 6]

    merged_path = tmp_path / "merged.pdf"
    merge_chunk_rendered_pdfs(
        src_path,
        [([0, 1], c0_path), ([3, 4], c1_path)],
        merged_path,
        continuation_indices,
    )

    with fitz.open(merged_path) as merged:
        assert len(merged) == 8  # 5 original pages + 1 (chunk 0) + 2 (chunk 1)
        assert "CHUNK0-PAGE-0" in merged[0].get_text()
        assert "CHUNK0-PAGE-1" in merged[1].get_text()
        assert "SRC-PAGE-2" in merged[2].get_text()
        assert "CHUNK0" not in merged[2].get_text() and "CHUNK1" not in merged[2].get_text()
        assert "CHUNK1-PAGE-3" in merged[3].get_text()
        assert "CHUNK1-PAGE-4" in merged[4].get_text()
        assert continuation_indices[1] == [5]
        assert continuation_indices[3] == [6, 7]
        assert "CONT-FOR-P1" in merged[5].get_text()
        assert "CONT-FOR-P3-A" in merged[6].get_text()
        assert "CONT-FOR-P3-B" in merged[7].get_text()


def test_layout_policy_release_chunk_memory_clears_finished_pages():
    """release_chunk_memory must free finished chunk caches while keeping other pages intact."""
    policy = object.__new__(LayoutPolicy)
    policy._page_static_grids = {0: "g0", 1: "g1", 20: "g20"}
    policy.continuations = defaultdict(list, {0: ["f0"], 20: ["f20"]})
    policy.source_characters = {0: ["c0"], 1: ["c1"], 20: ["c20"]}

    policy.release_chunk_memory([0, 1])
    assert list(policy._page_static_grids.keys()) == [20]
    assert list(policy.continuations.keys()) == [20]
    assert list(policy.source_characters.keys()) == [20]
