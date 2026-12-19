"""Regression tests for v0.30.2 fixes (F1-F4 from live bug-corpus testing)."""
from __future__ import annotations

import inspect
from types import SimpleNamespace

from linguafloat import (
    document_form_clip,
    document_pdf,
    document_references,
)


def test_f1_offpage_exclusion_also_runs_for_form_xobject_glyphs():
    src = inspect.getsource(document_form_clip.visible_form_characters)
    # Ensure offpage_exclusion is invoked in both form is None and form is not None branches
    assert src.count("offpage_exclusion(") >= 2


def test_f2_aps_rmp_author_year_bibliographic_publication():
    samples = [
        "Abanin, D. A., R. V. Gorbachev, K. S. Novoselov, A. K. Geim, and L. S. Levitov, 2011, Phys. Rev. Lett. 107, 096601.",
        "Adagideli, I., and G. E. W. Bauer, 2005, Phys. Rev. Lett. 95, 256602.",
        "Althammer, M., et al., 2013, Phys. Rev. B 87, 224401.",
        "Chen, L., F. Matsukura, and H. Ohno, 2013, Nat. Commun. 4(May), 2055.",
        "Azevedo, A., L. H. Vilela Leão, R. L. Rodriguez-Suarez, A. B. Oliveira, and S. M. Rezende, 2005, J. Appl. Phys. 97, 10C715.",
    ]
    for s in samples:
        assert document_references._bibliographic_entry(s) is True, s

    # Non-bibliographic prose with a year must NOT match
    assert document_references._bibliographic_entry(
        "In 2011, we measured the resistance at 300 K and found no change."
    ) is False


def test_f2_right_aligned_revtex_numbered_anchors_accepted():
    page = SimpleNamespace(number=4, rect=SimpleNamespace(width=612.0, height=792.0))
    # Simulate [1]-[9] at x0=58.6 and [10] shifted left to x0=54.0 (right-aligned REVTeX labels)
    lines = []
    y = 450.0
    for i in range(1, 11):
        x0 = 58.6 if i < 10 else 54.0
        lines.append({
            "text": f"[{i}] A. Author, Phys. Rev. Lett. {70 + i}, {1000 + i} (200{i % 10}).",
            "box": (x0, y, 290.0, y + 9.0),
            "size": 9.0,
            "horizontal": True,
            "bold": False,
        })
        y += 12.0
    cand = document_references._untitled_numbered_candidate(lines, page)
    assert cand is not None
    assert len(cand["groups"]) == 1


def test_f3_inline_note_inside_numbered_references_bridged():
    rows = [
        {"text": "[38] A. Author, Phys. Rev. Lett. 100, 010101 (2008).", "box": (54.0, 200.0, 290.0, 209.0), "size": 9.0, "horizontal": True},
        {"text": "[39] See Supplemental Material at [url] for details.", "box": (54.0, 220.0, 290.0, 229.0), "size": 9.0, "horizontal": True},
        {"text": "[40] B. Author, Phys. Rev. B 92, 155138 (2015).", "box": (54.0, 240.0, 290.0, 249.0), "size": 9.0, "horizontal": True},
    ]
    assert document_references._numbered_body_after_citations(rows) is None


def test_f4_batch_llm_translate_enables_adaptive_timeout_split():
    from linguafloat import document_engine
    engine_src = inspect.getsource(document_engine.create_babel_translator)
    pdf_src = inspect.getsource(document_pdf._translate_layout_pdf)
    assert "adaptive=is_batch" in engine_src
    assert "kwargs.get(\"adaptive\") and isinstance(exc, DocumentRequestError) and exc.timeout" in pdf_src


def test_f5_show_source_region_direct_clip_fallback_preserves_glyphs():
    from linguafloat import document_clip
    src = inspect.getsource(document_clip.show_source_region)
    assert "_same_glyphs(expected, g_all)" in src
    assert "cp.get_text().split() == src_page.get_text(clip=keep).split()" in src


def test_f6_repair_request_converts_recoverable_timeout_to_local_error():
    from linguafloat import document_core, document_scientific

    class _TimeoutTranslator:
        def request(self, messages, **kwargs):
            assert kwargs.get("recover_transport") is True
            raise document_core.DocumentRequestError(
                "timeout",
                timeout=True,
                details={"error_type": "APITimeoutError"},
            )

    import pytest
    with pytest.raises(document_core.DocumentError) as exc_info:
        document_scientific._repair_request(_TimeoutTranslator(), [], budget=[1], part="公式间文字补译")
    assert not isinstance(exc_info.value, document_core.DocumentRequestError)
    assert "公式旁文字补译失败" in str(exc_info.value)


def test_f7_oxford_nsr_vancouver_arxiv_and_asymmetric_column_split():
    # Oxford NSR / Vancouver style with optional dot, space before colon, multi-letter article ID, and arXiv
    samples = [
        "Litvin DB and Opechowski W. Spin groups. Physica 1974; 76 : 538–54.",
        "Šmejkal L, Sinova J, Jungwirth T. Beyond conventional ferromagnetism. Phys Rev X 2022; 12 : 031042.",
        "Šmejkal L, Gonzalez-Hernandez R, Jungwirth T et al. Crystal time-reversal. Sci Adv 2020; 6 : eaaz8809.",
        "Jaeschke-Ubiergo R, Bharadwaj V, Šmejkal L et al. Supercell altermagnets. arXiv: 2308.16662.",
        "Devlin J, Chang M, Lee K et al. BERT: pre-training. In: Proceedings of the 2019 Conference of NAACL.",
    ]
    for s in samples:
        assert document_references._bibliographic_entry(s) is True, s

    # Asymmetric 2-column page (left col 140..336, right col 347..543, page width 595 -> gutter at 342)
    page = SimpleNamespace(number=14, rect=SimpleNamespace(width=595.0, height=782.0))
    lines = [
        {"text": "Left column prose line number one here", "box": (140.6, 100.0, 336.7, 110.0), "size": 9.0, "horizontal": True},
        {"text": "Left column prose line number two here", "box": (140.6, 115.0, 336.7, 125.0), "size": 9.0, "horizontal": True},
        {"text": "Right column prose line number one here", "box": (347.3, 100.0, 543.4, 110.0), "size": 9.0, "horizontal": True},
        {"text": "Right column prose line number two here", "box": (347.3, 115.0, 543.4, 125.0), "size": 9.0, "horizontal": True},
        {"text": "Page 15 of 18", "box": (278.4, 752.7, 317.0, 760.7), "size": 8.0, "horizontal": True},
    ]
    split = document_references._reference_column_split(lines, page)
    assert split is not None and 336.7 < split < 347.3


def test_f8_filter_layout_paragraphs_allows_4pt_ascender_overhang():
    # Paragraph box protruding 2.1pt above reference box top (ascender padding) should be cleanly excluded, not error
    para = SimpleNamespace(
        unicode="Some reference column text",
        box=SimpleNamespace(x=315.1, y=50.7, x2=563.4, y2=742.95),
        pdf_paragraph_composition=[],
    )
    page = SimpleNamespace(
        page_number=43,
        cropbox=SimpleNamespace(box=SimpleNamespace(x=0.0, y=0.0, x2=612.0, y2=792.0)),
        pdf_paragraph=[para],
    )
    boundary = {
        "page": 43,
        "page_boxes": {"43": [[306.0, 51.15, 612.0, 792.0]]},
    }
    retained = []
    document_references.filter_layout_paragraphs(page, boundary, retain=lambda *a: retained.append(a))
    assert not page.pdf_paragraph
    assert not retained, "2.1pt ascender overhang must not trigger a red untranslated boundary error"


def test_v0304_non_prose_formula_label_filter_and_negative_controls():
    from linguafloat.document_layout import _is_non_prose_formula_label

    # Positive cases: pure chemical formulas & pure math symbols
    for positive in (
        "Mg 2 Fe Ir 5 B 2",
        "Ba 2 Co Si 2 O 7",
        "Ca 2 Co Te O 6",
        "−\nσx\nxx\n2\n",
        "0\nσx\nxx\n",
    ):
        assert _is_non_prose_formula_label(positive) is True, positive

    # Negative controls: must NEVER be skipped
    for negative in (
        "pH 7.4",
        "(a)",
        "Fig. 2",
        "In 2019",
        "No 5",
        "In 2",
        "MgB2 films are superconducting",
        "σ of 2",
    ):
        assert _is_non_prose_formula_label(negative) is False, negative


def test_v0304_month_range_zh_ignores_medical_durations_and_no_phantom_zero():
    from linguafloat import document_quantities

    # Medical durations must NOT be parsed as calendar month ranges
    m1, _ = document_quantities.assess("aged 6–12 months", "6–12月龄")
    assert m1 == "", m1
    m2, _ = document_quantities.assess("followed up for 3–6 months", "随访3–6月")
    assert m2 == "", m2
    # Numbers extraction without dates Counter must not introduce phantom 0 from 0000M..
    nums = document_quantities.numbers("October–December")
    assert not nums, nums


def test_v0304_no_raw_id_paragraph_write_in_document_pdf():
    src = inspect.getsource(document_pdf._translate_layout_pdf)
    assert "policy.paragraph_pages[id(paragraph)]" not in src
    assert "policy.paragraph_pages[policy.pid(paragraph)]" in src


def test_v0305_identifier_hyphen_not_parsed_as_negative_and_keeps_real_negatives():
    from linguafloat import document_quantities

    # Soft-hyphenated English identifier vs Chinese hyphenated or unhyphenated identifier
    m1, _ = document_quantities.assess("Antagonistic Activity Against Galectin-\xad1 and IL-6", "对半乳糖凝集素-1和白介素-6的拮抗活性")
    assert m1 == "", m1
    m2, _ = document_quantities.assess("Galectin-1 binds PLP-3", "半乳糖凝集素1结合PLP-3")
    assert m2 == "", m2
    # Real negative numbers after Chinese prepositions/verbs/nouns MUST remain negative (no \d+ backtracking!)
    m_neg_ok, _ = document_quantities.assess("stored at -20 °C with offset -5.2 mV", "气温-20°C下储存，偏置为-5.2 mV")
    assert m_neg_ok == "", m_neg_ok
    m_neg_deg, _ = document_quantities.assess("reading -5 degrees", "读数-5度")
    assert m_neg_deg == "", m_neg_deg
    m_neg_bad, _ = document_quantities.assess("stored at -20 °C", "气温20°C下储存")
    assert m_neg_bad != ""


def test_v0306_table_slices_prose_rejects_pseudo_tables_and_keeps_real_tables():
    import pymupdf as fitz
    from linguafloat.document_graphic_layout import _table_slices_prose

    # Pseudo-table whose left/right borders cut through two-column body prose
    pseudo = fitz.Rect(117.2, 38.0, 480.5, 754.5)
    sliced_words = [
        (40.0, 585.0, 100.0, 595.0, "spatial", 0, 0, 0),
        (103.0, 585.0, 155.0, 595.0, "confinement", 0, 0, 1),  # straddles x0=117.2
        (40.0, 600.0, 112.0, 610.0, "optical", 0, 1, 0),
        (120.0, 600.0, 170.0, 610.0, "coherent", 0, 1, 1),     # word-gap straddles x0=117.2
    ]
    assert _table_slices_prose(pseudo, sliced_words) is True

    # Real table: all cell words lie cleanly inside [39.7, 294.8]
    real_table = fitz.Rect(39.7, 65.9, 294.8, 285.2)
    real_words = [
        (42.5, 68.0, 82.0, 77.0, "Quantity", 0, 0, 0),
        (120.0, 68.0, 155.0, 77.0, "Silicon", 0, 0, 1),
        (200.0, 68.0, 240.0, 77.0, "Diamond", 0, 0, 2),
        (260.0, 68.0, 290.0, 77.0, "Units", 0, 0, 3),
        # Neighboring right-column prose separated by a wide gutter (>11pt)
        (306.1, 68.0, 360.0, 77.0, "absorption", 1, 0, 0),
    ]
    assert _table_slices_prose(real_table, real_words) is False


def test_v0306_discover_areas_trims_figure_box_that_swallowed_caption():
    import types
    import pymupdf as fitz
    from linguafloat.document_graphics import GraphicAnalyzer

    class _Box:
        def __init__(self, xyxy, cls=3, conf=0.769):
            self.xyxy = xyxy
            self.cls = cls
            self.conf = conf

    class _Pred:
        names = {3: "figure"}

        def __init__(self, boxes):
            self.boxes = boxes

    class _FakeModel:
        def predict(self, img, imgsz=1024):
            # Scale=2 coordinates matching [113.4, 49.8, 487.2, 564.7]
            return [_Pred([_Box([226.8, 99.6, 974.4, 1129.4], cls=3, conf=0.769)])]

    class _Ctrl:
        def checkpoint(self):
            pass

    doc = fitz.open()
    page = doc.new_page(width=595.3, height=790.9)
    # Draw figure area content and an embedded Fig. 1 | caption starting at y=459.5
    page.insert_text((140, 100), "Diamond or silicon crystal", fontsize=9)
    page.insert_text(
        (39.7, 468.0),
        "Fig. 1 | Generation and detection of valley-polarized electrons",
        fontsize=8.5,
    )
    ga = GraphicAnalyzer(store=None, control=_Ctrl(), emit=lambda *a, **k: None)
    ga.model = _FakeModel()
    areas = ga.discover_areas(page, "digest-test")
    assert len(areas) == 1
    assert areas[0]["kind"] == "figure"
    assert areas[0]["evidence"] == "layout-model+native-caption"
    # Box bottom must be trimmed cleanly above the Fig. 1 caption
    assert areas[0]["box"][3] < 462.0
    doc.close()


def test_v0306_article_history_joined_dates_and_iso_dates_match():
    from linguafloat import document_quantities as dq

    cases = [
        ("Received 12 September 2012Accepted 8 April 2013", "收稿：2012年9月12日 录用：2013年4月8日"),
        ("Received:May 16, 2012Revised: October 25, 2012", "收稿：2012年5月16日 修订：2012年10月25日"),
        ("Available online 12 November 20212590-1575/©", "2021年11月12日在线发表 2590-1575/©"),
        ("Received 31st July 2017, Accepted 28th October 2017", "收稿：2017-07-31，录用：2017-10-28"),
        ("Received 31stJuly 2017, Accepted 28th October 2017", "收稿日期：2017年7月31日，录用日期：2017年10月28日"),
        ("available in January, 2010.", "将于2010年1月出版。"),
    ]
    for src, cand in cases:
        msg, _ = dq.assess(src, cand)
        assert msg == "", f"{src!r} vs {cand!r} -> {msg!r}"

    # Wrong date MUST still fail validation
    bad_msg, _ = dq.assess("Received 12 September 2012", "收稿：2013-09-12")
    assert bad_msg != ""


def test_v0307_spelled_out_one_and_zero_math_words():
    from linguafloat import document_quantities as dq

    # Both digit and Chinese numeral translations must pass
    assert dq.assess("it would reduce to one when small", "当粒子很小时会简化为 1")[0] == ""
    assert dq.assess("it would reduce to one when small", "当粒子很小时会简化为一")[0] == ""
    assert dq.assess("intercept at zero concentration", "在 0 浓度处的截距")[0] == ""
    assert dq.assess("intercept at zero concentration", "在零浓度处的截距")[0] == ""
    # Unrelated "one of" must NOT swallow an invented digit 1
    assert dq.assess("one of the samples was tested", "检测了 1 个样品中的 2 个")[0] != ""


def test_v0307_defer_preserves_unchanged_non_cjk_without_untranslated_flag():
    from types import SimpleNamespace
    from babeldoc.format.pdf.document_il import Box
    from linguafloat.document_layout import LayoutPolicy

    policy = LayoutPolicy(SimpleNamespace(checkpoint=lambda: None))
    page = SimpleNamespace(page_number=1)
    p = SimpleNamespace(
        box=Box(100, 500, 140, 505),
        xobj_id=-1,
        unicode="P. ovata Forssk.",
        pdf_paragraph_composition=[],
        scale=1,
    )
    sid = policy.pid(p)
    policy.original_boxes[sid] = Box(100, 500, 140, 505)
    policy.source_texts[sid] = "Xyl (72.17%), Ara (20.65%), Rha (2.28%)"
    p.unicode = "Xyl (72.17%)、Ara (20.65%)、Rha (2.28%)"
    policy.defer(None, p, page, [])
    retained = policy.retained_regions[1]
    assert len(retained) == 1
    assert retained[0].get("kind") == "graphic_source"
    assert retained[0].get("preserve_reason") == "unchanged_non_cjk"
    assert retained[0].get("status") != "untranslated"

    # A paragraph whose translation HAS Chinese must still be flagged untranslated if deferred
    p2 = SimpleNamespace(
        box=Box(100, 480, 140, 485),
        xobj_id=-1,
        unicode="剂量",
        pdf_paragraph_composition=[],
        scale=1,
    )
    sid2 = policy.pid(p2)
    policy.original_boxes[sid2] = Box(100, 480, 140, 485)
    policy.source_texts[sid2] = "Dosage"
    policy.defer(None, p2, page, [])
    assert policy.retained_regions[1][-1].get("status") == "untranslated"


def test_v0307_expanded_boxes_includes_upward_micro_expansion():
    from babeldoc.format.pdf.document_il import Box
    from linguafloat.document_layout import expanded_boxes

    # Horizontal table rule directly below box (y=708..709) blocks downward expansion
    box = Box(100, 709.5, 130, 714.5)
    obstacles = [(50, 708.0, 500, 709.2)]
    candidates = list(expanded_boxes(box, obstacles, (0, 0, 595, 790)))
    assert any(c.y2 > box.y2 for c in candidates), "Expected upward micro-expansion when downward is blocked by a rule"


def test_v0307_round2_dates_vol_pp_and_atom_hyphens():
    from linguafloat import document_quantities as dq

    # 37_Qin: day-first without year ("14 August")
    assert dq.assess("Received 14 August; accepted 23 December 2009.", "2009年8月14日收稿；2009年12月23日录用。")[0] == "" or dq.assess("Received 14 August; accepted 23 December 2009.", "8月14日收稿；2009年12月23日录用。")[0] == ""
    assert dq.assess("Received 14 August; accepted 23 December 2009.", "8月14日收稿；2009年12月23日录用。")[0] == ""
    # 28_Martens: VOL.284, pp.24673, September11, 2009
    assert dq.assess(
        "VOL.284, NO.37, pp.24673–24677, September11, 2009",
        "第284卷，第37期，第24673–24677页，2009年9月11日",
    )[0] == ""
    # 09_Hu: May16, 2012 joined month+day
    assert dq.assess("Received: May16, 2012 Revised: October25, 2012", "收稿：2012年5月16日 修订：2012年10月25日")[0] == ""
    # 06_Yin: NMR atom-position identifiers H-2 / C-2 / O-3 must not be parsed as negative
    assert dq.assess("signals corresponded to H-1, H-2, and C-3", "信号对应于H1、H2和C3")[0] == ""
    assert dq.assess("x-2 = 0", "x+2 = 0")[0] != ""


def test_v0307_round3_duplicate_badge_rect_still_detected_as_running_metadata():
    import pymupdf as fitz
    from linguafloat.document_structure import _running_metadata

    doc = fitz.open()
    for i in range(3):
        p = doc.new_page(width=625.4, height=818.4)
        y = 58.0 if i == 0 else 47.0
        # Draw TWO identical green badge rects (like ACS J. Agric. Food Chem.)
        for _ in range(2):
            p.draw_rect(fitz.Rect(529.2, y, 570.0, y + 14.0), fill=(0.23, 0.47, 0.28), color=None)
        p.insert_text((536.4, y + 10.0), "Article", fontsize=8.0, color=(1, 1, 1))
    meta = _running_metadata(doc[0])
    assert len(meta) == 1 and meta[0]["text"] == "Article"
    doc.close()


def test_v0307_round3_vancouver_and_suppl_paren_not_ref_label():
    from linguafloat import document_references as dr

    # "2):S187–91." wrapped from "(Suppl\n2):S187–91." must NOT be parsed as reference #2
    assert dr._reference_number({"text": "2):S187–91."}) is None
    assert dr._reference_number({"text": "49. Griffin I, Davila P."}) == 49
    # PubMed/Vancouver semicolon publication formats
    assert dr._bibliographic_publication("Trends Food Sci Technol 1998;9(8–9):328–35.") is True
    assert dr._bibliographic_publication("EFSA Journal 2010;8(10):1809.") is True
    assert dr._bibliographic_publication("J Nutr 1999;129(7 Suppl): 1407S–11S.") is True
