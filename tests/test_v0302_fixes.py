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
    src = inspect.getsource(document_pdf._translate_layout_pdf)
    assert "adaptive=is_batch" in src
    assert "kwargs.get(\"adaptive\") and isinstance(exc, DocumentRequestError) and exc.timeout" in src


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
