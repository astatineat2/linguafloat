"""Regression tests for v0.35.5 digital layout, scanned-OCR concurrency/thresholds, and blind audit fixes."""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pymupdf as fitz
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))


def _make_char(ch: str, x: float, y: float, x2: float, y2: float, *, font_id: int = 1, size: float = 9.0, xobj_id=None):
    from babeldoc.format.pdf.document_il import Box, PdfCharacter, PdfStyle
    box = Box(x=x, y=y, x2=x2, y2=y2)
    style = PdfStyle(font_id=font_id, font_size=size)
    return PdfCharacter(
        box=box,
        visual_bbox=SimpleNamespace(box=box),
        char_unicode=ch,
        pdf_style=style,
        xobj_id=xobj_id,
    )


def test_d1_diacritic_guard_keeps_math_ddot_and_heals_prose_umlaut():
    from babeldoc.format.pdf.document_il import (
        Box, Page, PdfLine, PdfParagraph, PdfParagraphComposition, PdfSameStyleCharacters, PdfStyle,
    )
    from babeldoc.format.pdf.document_il.midend import styles_and_formulas as saf
    from linguafloat.document_babeldoc_patch import BabelDocPatchTransaction, add_diacritic_formula_guards
    from linguafloat.document_geometry import normalize_spacing_diacritics

    # 1. Context-aware guard: prose f¨ur flips ¨ to False, math \ddot{x} (x in formula_font_ids=2) keeps ¨ as True!
    tx = BabelDocPatchTransaction()
    add_diacritic_formula_guards(tx)
    prose_chars = [
        _make_char("f", 10, 100, 14, 109, font_id=1),
        _make_char("\u00a8", 14.5, 106, 18.5, 109, font_id=1),
        _make_char("u", 14.2, 100, 19.0, 107, font_id=1),
        _make_char("r", 19.2, 100, 23.0, 107, font_id=1),
    ]
    math_chars = [
        _make_char("\u00a8", 50.5, 106, 54.5, 109, font_id=1),
        _make_char("x", 50.2, 100, 55.0, 107, font_id=2),  # formula font!
    ]
    dummy_stage = SimpleNamespace(
        font_mapper=SimpleNamespace(has_char=lambda c: True),
        translation_config=SimpleNamespace(formular_char_pattern=None),
    )
    with tx:
        p_tags, _ = saf.StylesAndFormulas._classify_characters_in_composition(
            dummy_stage,
            PdfParagraphComposition(pdf_line=PdfLine(box=Box(10, 100, 23, 109), pdf_character=prose_chars)),
            formula_font_ids={2},
            first_is_bullet_so_far=False,
            line_index=0,
        )
        m_tags, _ = saf.StylesAndFormulas._classify_characters_in_composition(
            dummy_stage,
            PdfParagraphComposition(pdf_line=PdfLine(box=Box(50, 100, 55, 109), pdf_character=math_chars)),
            formula_font_ids={2},
            first_is_bullet_so_far=False,
            line_index=0,
        )
    assert [tag for _, tag, _ in p_tags] == [False, False, False, False]
    assert [tag for _, tag, _ in m_tags] == [True, True]

    # 2. Spatial composition preserves implicit LaTeX word spaces (P0-1) and handles dotless ı (P2-1)
    chars_no_explicit_space = [
        _make_char("f", 10, 100, 14, 109),
        _make_char("\u00a8", 14.5, 106, 18.5, 109),
        _make_char("u", 14.2, 100, 19.0, 107),
        _make_char("r", 19.2, 100, 23.0, 107),
        # Implicit word gap of 4pt (no space PdfCharacter!)
        _make_char("M", 27.5, 100, 34.0, 109),
        _make_char("\u00b4", 34.2, 106, 37.5, 109),
        _make_char("\u0131", 34.2, 100, 37.5, 107),
    ]
    run = PdfSameStyleCharacters(
        box=Box(10, 100, 38, 109),
        pdf_style=PdfStyle(font_id=1, font_size=9.0),
        pdf_character=chars_no_explicit_space,
    )
    para = PdfParagraph(
        box=Box(10, 100, 38, 109),
        unicode="f\u00a8ur M\u00b4\u0131",
        layout_label="plain text",
        pdf_paragraph_composition=[PdfParagraphComposition(pdf_same_style_characters=run)],
    )
    page = Page(page_number=0, pdf_paragraph=[para])
    assert normalize_spacing_diacritics(page) == 2
    assert para.unicode == "für Mí"


def test_d1_repair_edge_clipped_words_respects_kerning_and_implicit_spaces():
    from babeldoc.format.pdf.document_il import (
        Box, Page, PdfParagraph, PdfParagraphComposition, PdfSameStyleCharacters, PdfStyle,
    )
    from linguafloat.document_geometry import repair_edge_clipped_words

    # Tight intra-word kerning (<=0.20*9 = 1.8pt) heals In|st and an|d, while a 3.5pt word gap ('X') is NOT absorbed!
    body_chars = [
        _make_char("s", 100, 200, 104, 209),
        _make_char("t", 104.2, 200, 108, 209),
        # Implicit word space (4pt gap)
        _make_char("a", 112, 200, 116.5, 209),
        _make_char("n", 116.7, 200, 121, 209),
    ]
    orphans = [
        _make_char("X", 84, 200, 88, 209),       # 3.5pt left of 'I' -> word gap, MUST NOT be absorbed
        _make_char("I", 91.5, 200, 95, 209),
        _make_char("n", 95.3, 200, 99.2, 209),    # 0.8pt left of 's'
        _make_char("d", 121.5, 200, 126.5, 209),  # 0.5pt right of 'n'
    ]
    run = PdfSameStyleCharacters(box=Box(100, 200, 121, 209), pdf_style=PdfStyle(font_id=1, font_size=9.0), pdf_character=body_chars)
    para = PdfParagraph(
        box=Box(100, 200, 121, 209),
        unicode="st an",
        layout_label="plain text",
        pdf_paragraph_composition=[PdfParagraphComposition(pdf_same_style_characters=run)],
    )
    page = Page(page_number=0, pdf_paragraph=[para], pdf_character=orphans)
    changes = repair_edge_clipped_words(page)
    assert len(changes) == 2
    assert para.unicode == "Inst and"
    assert [c.char_unicode for c in page.pdf_character] == ["X"]

    # Round-2 P1-1: partial fallback_line must NOT be split / double-owned, and formula fallback_line must be ignored
    from babeldoc.format.pdf.document_il import PdfFormula
    b2 = [_make_char("s", 100, 300, 104, 309), _make_char("t", 104.2, 300, 108, 309)]
    p2 = PdfParagraph(
        box=Box(100, 300, 108, 309), unicode="st", layout_label="plain text",
        pdf_paragraph_composition=[PdfParagraphComposition(pdf_same_style_characters=PdfSameStyleCharacters(
            box=Box(100, 300, 108, 309), pdf_style=PdfStyle(font_id=1, font_size=9.0), pdf_character=b2))],
    )
    # Partial fallback_line: 'n' touches 's' (0.8pt), but 'I' has font_id=2 -> cannot absorb full fallback_line -> MUST roll back!
    fb_partial = PdfParagraph(
        box=Box(91, 300, 99.2, 309), unicode="In", layout_label="fallback_line",
        pdf_paragraph_composition=[PdfParagraphComposition(pdf_same_style_characters=PdfSameStyleCharacters(
            box=Box(91, 300, 99.2, 309), pdf_style=PdfStyle(font_id=1, font_size=9.0),
            pdf_character=[_make_char("I", 91, 300, 95, 309, font_id=2), _make_char("n", 95.3, 300, 99.2, 309, font_id=1)]))],
    )
    # Formula fallback_line: touching right of 't' -> MUST be skipped!
    fb_formula = PdfParagraph(
        box=Box(108.5, 300, 113, 309), unicode="x", layout_label="fallback_line",
        pdf_paragraph_composition=[PdfParagraphComposition(pdf_formula=PdfFormula(
            box=Box(108.5, 300, 113, 309), pdf_character=[_make_char("x", 108.5, 300, 113, 309)],
            pdf_curve=[], x_offset=0, y_offset=0, x_advance=0))],
    )
    page2 = Page(page_number=0, pdf_paragraph=[p2, fb_partial, fb_formula], pdf_character=[])
    assert repair_edge_clipped_words(page2) == []
    assert p2.unicode == "st"
    assert len(page2.pdf_paragraph) == 3


def test_d2_attach_radical_vinculum_even_above_formula_top():
    from babeldoc.format.pdf.document_il import (
        Box, Page, PdfCurve, PdfFormula, PdfParagraph, PdfParagraphComposition, PdfStyle,
    )
    from linguafloat.document_geometry import attach_formula_rules

    # Vinculum sits 1.2pt ABOVE formula.box.y2 and extends 1.5pt right of italic radicand (P1-4)
    sqrt_char = _make_char("\u221a", 525.8, 531.2, 534.1, 541.0)
    d_char = _make_char("D", 534.1, 530.5, 542.0, 540.5)
    t_char = _make_char("\u03c4", 542.0, 530.5, 547.0, 540.5)
    formula = PdfFormula(
        box=Box(525.8, 530.5, 547.0, 541.0),
        pdf_character=[sqrt_char, d_char, t_char],
        pdf_curve=[],
        x_offset=0, y_offset=0, x_advance=0,
    )
    vinculum = PdfCurve(box=Box(534.1, 542.0, 548.5, 542.4))
    para = PdfParagraph(
        box=Box(520, 528, 555, 550),
        pdf_style=PdfStyle(font_id=1, font_size=10.0),
        pdf_paragraph_composition=[PdfParagraphComposition(pdf_formula=formula)],
    )
    page = Page(page_number=0, pdf_paragraph=[para], pdf_curve=[vinculum])
    attached = attach_formula_rules(page)
    assert attached == 1
    assert vinculum in formula.pdf_curve
    assert vinculum not in page.pdf_curve


def test_d3_printed_page_numbers_handles_suppressed_first_and_frontmatter():
    from linguafloat.document_contents import printed_page_numbers

    doc = fitz.open()
    try:
        for i in range(6):
            p = doc.new_page(width=600, height=800)
            p.insert_text((72, 120), f"Section {i + 1} content")
            if i >= 2:  # Two unnumbered frontmatter pages -> body page 1 starts at PDF index 2
                p.insert_text((540, 36), str(i - 1))
        nums = printed_page_numbers(doc)
        assert {1, 2, 3, 4}.issubset(set(nums.keys()))
    finally:
        doc.close()


def test_d4_trim_ruled_table_bleed_protects_caption_and_keeps_open_bottom_tables():
    from linguafloat.document_geometry import source_graphic_area

    doc = fitz.open()
    try:
        # Case A: Full ruled table with caption/footnote bleed -> trims both cleanly
        p = doc.new_page(width=600, height=800)
        p.insert_text((100, 72), "Table 1. Newly discovered altermagnetic materials verified by DFT.")
        p.draw_line((100, 80), (500, 80))
        p.insert_text((100, 120), "Nb2FeB2   P4/mbm   g-wave")
        p.draw_line((100, 680), (500, 680))
        p.insert_text((100, 692), "The table also lists the non-magnetic space group and wave anisotropy.")
        out = source_graphic_area(p, {"kind": "table", "box": [95, 70, 505, 692]})
        assert out["box"][1] >= 78.0
        assert out["box"][3] <= 682.0

        # Case B: Open-bottom table (only top rule + header rule, no bottom rule) -> MUST NOT truncate body!
        p2 = doc.new_page(width=600, height=800)
        p2.draw_line((100, 80), (500, 80))
        p2.insert_text((100, 95), "Col1   Col2   Col3   Col4")
        p2.draw_line((100, 105), (500, 105))
        p2.insert_text((100, 140), "Data row one with four words here")
        p2.insert_text((100, 300), "Final data row near bottom")
        out2 = source_graphic_area(p2, {"kind": "table", "box": [95, 78, 505, 320]})
        assert out2["box"][3] == pytest.approx(320.0)
    finally:
        doc.close()


def test_d5_numbered_body_after_citations_keeps_endnote_but_rejects_large_body_heading():
    from linguafloat.document_references import _numbered_body_after_citations

    endnote_rows = [
        {"text": "[1] A. Smith et al., Phys. Rev. Lett. 96, 123456 (2006).", "box": [306, 205, 550, 215], "size": 8.0},
        {"text": "[2] B. Jones, Rev. Mod. Phys. 87, 1213 (2015).", "box": [306, 220, 550, 230], "size": 8.0},
        {"text": "[3] Alternatively, the product of the fraction of electrons can be used.", "box": [306, 235, 550, 265], "size": 8.0},
    ]
    assert _numbered_body_after_citations(endnote_rows) is None

    # Larger-font full-width body section after references MUST NOT be swallowed (P1-8)
    body_after_rows = [
        {"text": "[1] A. Smith et al., Phys. Rev. Lett. 96, 123456 (2006).", "box": [306, 205, 550, 215], "size": 8.0},
        {"text": "[2] B. Jones, Rev. Mod. Phys. 87, 1213 (2015).", "box": [306, 220, 550, 230], "size": 8.0},
        {"text": "[3] Detailed experimental methods for sample preparation.", "box": [72, 260, 540, 274], "size": 12.0},
    ]
    assert _numbered_body_after_citations(body_after_rows) is body_after_rows[2]


def test_d6_quantities_kerning_digits_strict_boundaries():
    from linguafloat.document_quantities import assess

    assert assess("there exist over 90 0 0 0 magnetic materials.", "现有超过90000种磁性材料。")[0] == ""
    assert assess("over 90 0 0 0.", "超过90000。")[0] == ""
    assert assess("commit ID is e9aee57a00 9f6c2150cf68fc173c2af30 94a7205.", "提交 ID 为 e9aee57a009f6c2150cf68fc173c2af3094a7205。")[0] == ""
    assert assess("there exist over 90 0 0 0 magnetic materials", "现有超过9000种磁性材料")[0] != ""
    # Unrelated adjacent small numbers MUST NOT silently merge ("1 2" -> "12") (P1-6)
    assert assess("groups 1 2 were tested", "测试了第 12 组")[0] != ""


def test_d7_link_anchors_disambiguates_duplicate_uri_and_blocks_prefix_or_substring_misbind():
    from linguafloat.document_link_anchors import restore

    src = fitz.open()
    tgt = fitz.open()
    try:
        sp = src.new_page(width=600, height=800)
        tp = tgt.new_page(width=600, height=800)
        # 1. Duplicate DOI in header (unlinked) and bottom paragraph (linked)
        sp.insert_text((380, 30), "https://doi.org/10.1038/s41567-025-02822-y", fontsize=8)
        sp.insert_text((380, 675), "https://doi.org/10.1038/s41567-025-02822-y", fontsize=8)
        doi_box = sp.search_for("https://doi.org/10.1038/s41567-025-02822-y")[-1]
        sp.insert_link({"kind": fitz.LINK_URI, "from": doi_box, "uri": "https://doi.org/10.1038/s41567-025-02822-y"})
        tp.insert_text((380, 30), "https://doi.org/10.1038/s41567-025-02822-y", fontsize=8)
        tp.insert_text((310, 665), "https://doi.org/10.1038/s41567-025-02822-y", fontsize=8)

        # 2. Tightly stacked emails (0.4pt bbox touch)
        sp.insert_text((55, 565), "a@ruc.edu.cn", fontsize=8)
        sp.insert_text((55, 574), "b@ruc.edu.cn", fontsize=8)
        a_box = sp.search_for("a@ruc.edu.cn")[0]
        b_box = sp.search_for("b@ruc.edu.cn")[0]
        sp.insert_link({"kind": fitz.LINK_URI, "from": a_box, "uri": "mailto:a@ruc.edu.cn"})
        sp.insert_link({"kind": fitz.LINK_URI, "from": b_box, "uri": "mailto:b@ruc.edu.cn"})
        tp.insert_text((55, 565), "a@ruc.edu.cn", fontsize=8)
        tp.insert_text((55, 574), "b@ruc.edu.cn", fontsize=8)
        tp.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(a_box.x0, a_box.y0, a_box.x1, b_box.y0 + 0.4), "uri": "mailto:a@ruc.edu.cn"})

        # 3. Prefix/substring guards (P1-7): "Fig. 1" must NOT bind to "Fig. 10"; "IN" must NOT bind to "protein"
        sp.insert_text((60, 200), "Fig. 1", fontsize=9)
        sp.insert_text((60, 230), "IN", fontsize=9)
        sp.insert_link({"kind": fitz.LINK_URI, "from": sp.search_for("Fig. 1")[0], "uri": "https://example.org/fig1"})
        sp.insert_link({"kind": fitz.LINK_URI, "from": sp.search_for("IN")[0], "uri": "https://example.org/in"})
        tp.insert_text((60, 200), "Fig. 10 shows results", fontsize=9)
        tp.insert_text((60, 230), "protein folding", fontsize=9)

        src_bytes, tgt_bytes = src.tobytes(), tgt.tobytes()
    finally:
        src.close()
        tgt.close()
    with fitz.open("pdf", src_bytes) as s2, fitz.open("pdf", tgt_bytes) as t2:
        added = restore(s2[0], t2[0])
        assert added == 2
        uris = {l["uri"] for l in t2[0].get_links() if l.get("uri")}
        assert "https://doi.org/10.1038/s41567-025-02822-y" in uris
        assert "mailto:b@ruc.edu.cn" in uris
        assert "https://example.org/fig1" not in uris
        assert "https://example.org/in" not in uris

    # Round-2 P1-2: bilingual right-panel offset=(620, 0) uses region coordinates and preserves column dx_limit
    src_bi = fitz.open()
    tgt_bi = fitz.open()
    try:
        sp = src_bi.new_page(width=600, height=800)
        tp = tgt_bi.new_page(width=1220, height=800)
        # Wide link spanning across page center on source (x=240..360 vs 0.45..0.55*600 = 270..330) -> translated at x=620+460
        sp.insert_text((260, 400), "Fig. S1", fontsize=9)
        sp.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(240, 390, 360, 404), "uri": "https://example.org/figs1"})
        tp.insert_text((620 + 460, 400), "Fig. S1", fontsize=9)
        sb, tb = src_bi.tobytes(), tgt_bi.tobytes()
    finally:
        src_bi.close()
        tgt_bi.close()
    with fitz.open("pdf", sb) as s3, fitz.open("pdf", tb) as t3:
        assert restore(s3[0], t3[0], offset=(620, 0)) == 1
        assert "https://example.org/figs1" in {l["uri"] for l in t3[0].get_links() if l.get("uri")}

    # Full-book regression: mixed CJK/Latin search_for split rects merge cleanly into one clickable rect
    from linguafloat.document_link_anchors import _merge_search_rects
    merged = _merge_search_rects([fitz.Rect(269.7, 660.5, 279.7, 674.8), fitz.Rect(281.8, 664.9, 291.3, 674.8)])
    assert len(merged) == 1
    assert list(merged[0]) == pytest.approx([269.7, 660.5, 291.3, 674.8], abs=1e-3)


def test_s1_scan_page_translates_concurrently_with_per_thread_location_and_deterministic_order(monkeypatch):
    from linguafloat import document_scan_layout as dsl

    # Create valid 1-page overlay PDF bytes and 1x1 white PNG bytes so Stage 3 actually executes end-to-end (P2-6)
    overlay_doc = fitz.open()
    ov_page = overlay_doc.new_page(width=600, height=800)
    ov_page.insert_text((60, 80), "ok", fontsize=8)
    overlay_bytes = overlay_doc.tobytes()
    overlay_doc.close()

    from PIL import Image
    import io
    buf_rgb, buf_mask = io.BytesIO(), io.BytesIO()
    Image.new("RGB", (10, 10), (255, 255, 255)).save(buf_rgb, format="PNG")
    Image.new("L", (10, 10), 255).save(buf_mask, format="PNG")
    patch_bytes = (buf_rgb.getvalue(), buf_mask.getvalue())

    doc = fitz.open()
    try:
        p = doc.new_page(width=600, height=800)
        for i in range(6):
            p.insert_text((60, 80 + i * 60), f"Sample scanned paragraph number {i + 1} with plain prose.")
        regions = [
            {"box": [55, 68 + i * 60, 420, 90 + i * 60],
             "text": f"Sample scanned paragraph number {i + 1} with plain prose.",
             "lines": [{"box": [55, 68 + i * 60, 420, 90 + i * 60],
                        "text": f"Sample scanned paragraph number {i + 1} with plain prose.",
                        "confidence": 0.99, "horizontal": True}],
             "label": "plain text"}
            for i in range(6)
        ]
        analyzer = SimpleNamespace(regions=lambda page, kind, digest: regions)

        active = 0
        max_active = 0
        seen_locations = []
        lock = threading.Lock()
        tls = threading.local()

        class DummyTranslator:
            job = SimpleNamespace(target="zh-Hans", skip_references=False, chinese_font="", latin_font="")
            control = SimpleNamespace(checkpoint=lambda: None)
            gate = SimpleNamespace(maximum=6)

            @property
            def location(self):
                return getattr(tls, "loc", "")

            @location.setter
            def location(self, value):
                tls.loc = value

            def translate(self, text):
                nonlocal active, max_active
                with lock:
                    active += 1
                    max_active = max(max_active, active)
                    seen_locations.append(self.location)
                time.sleep(0.08)
                with lock:
                    active -= 1
                num = [tok for tok in text.split() if tok.isdigit()][0]
                return f"示例扫描段落 {num}"

        translator = DummyTranslator()
        monkeypatch.setattr(dsl, "ink_patch", lambda page, region: ((patch_bytes[0], region["box"], patch_bytes[1]), ""))
        monkeypatch.setattr(dsl, "fit_translation", lambda page, region, text, target, ctrl: (overlay_bytes, {"font_size": 9.0}))
        res, retained, placed = dsl.translate_scan_page(doc, 0, "scan_ocr", analyzer, "dig", translator, lambda ev: None)
        res.close()
        assert max_active >= 2
        assert len(placed) == 6
        assert [item["text"] for item in placed] == [f"示例扫描段落 {i + 1}" for i in range(6)]
        assert set(seen_locations) == {f"扫描 PDF 第 1 页，区域 {i + 1}" for i in range(6)}
    finally:
        doc.close()


def test_a1_a3_pdf_blind_audit_textbox_fast_and_cli_parse():
    import pdf_blind_audit as pba

    assert pba._parse_pages_arg("1-3,5") == [1, 2, 3, 5]
    assert pba._parse_pages_arg(None) is None

    # P1-9: _textbox_fast must NOT grab an adjacent line merely touching the box edge by 0.5pt
    doc = fitz.open()
    try:
        pg = doc.new_page(width=400, height=400)
        pg.insert_text((50, 100), "Neighboring line above", fontsize=10)
        w = pg.get_text("words")[0]
        # Box strictly below word center, only grazing bottom edge by 0.5pt
        empty_below = fitz.Rect(50, w[3] - 0.5, 300, w[3] + 25)
        assert pba._textbox_fast(pg, empty_below, {}) == ""
    finally:
        doc.close()

    # A1: _detect_glyph_overlaps catches genuine same-line overlap across distinct original vs translated fonts
    orig = fitz.open()
    tgt = fitz.open()
    try:
        op = orig.new_page(width=400, height=400)
        tp = tgt.new_page(width=400, height=400)
        op.insert_text((60, 100), "Original", fontsize=11, fontname="helv")
        tp.insert_text((60, 100), "Original", fontsize=11, fontname="helv")
        tp.insert_text((60, 100), "Overlap", fontsize=11, fontname="tiro")
        o_bytes, t_bytes = orig.tobytes(), tgt.tobytes()
    finally:
        orig.close()
        tgt.close()
    with fitz.open("pdf", o_bytes) as o2, fitz.open("pdf", t_bytes) as t2:
        assert len(pba._detect_glyph_overlaps(o2[0], t2[0])) >= 1


def test_s3_s4_s5_scan_compat_glyphs_cardinal_words_and_minor_graze_trim():
    from linguafloat import document_scan_layout as dsl
    from linguafloat.document_quantities import assess
    from linguafloat.document_scan_recovery import trim_minor_box_grazes

    # S3: china-s missing compatibility glyphs (∆ U+2206, − U+2212, µ U+00B5, ≃ U+2243, multi-char superscripts, ZWSP)
    font = fitz.Font("china-s")
    raw = "能量差 ∆E = 10⁻⁵ µeV ≃ 10¹⁰\u200b 和 Cr³⁺ 3d⁴"
    norm = dsl._normalize_scan_glyphs(raw, font)
    assert all(font.has_glyph(ord(c)) for c in norm if not c.isspace())
    assert "\u0394E" in norm and "10^-5" in norm and "10^10" in norm and "Cr^3+" in norm and "3d^4" in norm
    assert "\u03bc" in norm and "\u2248" in norm

    # S4: English cardinal words match exact Arabic surplus, while impersonal 'one', wrong digits,
    # scaled magnitudes ("two thousand" -> 2), and compound numbers ("twenty-five" -> 20) still fail
    assert assess("used three samples with three domains", "使用了 3 个样品，共有 3 种畴")[0] == ""
    assert assess("only one of the seven frequency branches matches", "7 个频率分支中只有 1 个吻合")[0] == ""
    assert assess("three samples were measured", "测量了 4 个样品")[0] != ""
    assert assess("one can see that the curve rises", "可以看出 1 条曲线上升")[0] != ""
    assert assess("two thousand samples were tested", "测试了 2 个样品")[0] != ""
    assert assess("twenty-five samples were tested", "测试了 20 个样品")[0] != ""

    # S5: trim_minor_box_grazes trims a 1.5pt padding graze when ink is clear, but never trims a 6pt deep overlap
    doc = fitz.open()
    try:
        pg = doc.new_page(width=400, height=400)
        pg.insert_text((60, 100), "Upper line text", fontsize=9)
        pg.insert_text((60, 130), "Lower paragraph line one", fontsize=9)
        pg.insert_text((60, 144), "Lower paragraph line two", fontsize=9)
        # Upper box ends at y=110.0; lower box has padding starting at y=108.5 (1.5pt graze, ink starts at y~121)
        upper = {"box": [55.0, 90.0, 260.0, 110.0], "lines": [{"box": [58.0, 92.0, 160.0, 103.0], "text": "Upper line text"}], "reason": "preserved"}
        lower = {"box": [55.0, 108.5, 260.0, 152.0], "lines": [
            {"box": [58.0, 121.0, 220.0, 132.0], "text": "Lower paragraph line one"},
            {"box": [58.0, 135.0, 220.0, 146.0], "text": "Lower paragraph line two"},
        ], "reason": ""}
        deep = {"box": [55.0, 180.0, 260.0, 220.0], "lines": [{"box": [58.0, 190.0, 200.0, 202.0], "text": "Deep"}], "reason": ""}
        deep_nb = {"box": [55.0, 174.0, 260.0, 186.0], "lines": [{"box": [58.0, 175.0, 200.0, 185.0], "text": "Nb"}], "reason": "preserved"}
        trim_minor_box_grazes(pg, [upper, lower, deep, deep_nb])
        assert not fitz.Rect(upper["box"]).intersects(fitz.Rect(lower["box"]))
        assert lower["box"][1] > upper["box"][3]
        assert fitz.Rect(deep["box"]).intersects(fitz.Rect(deep_nb["box"]))  # 6pt overlap untouched
    finally:
        doc.close()
