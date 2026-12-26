"""Regression tests for v0.35.3 class-level PDF translation & QA fixes (B1-B7).

Every fix includes 3-way controls:
  1. Target failing class case;
  2. Similar must-not-touch negative control;
  3. Known-good control.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pymupdf as fitz
import pytest

from linguafloat.document_contents import split_contents
from linguafloat.document_core import JobControl
from linguafloat.document_failures import mark_pdf
from linguafloat.document_layout import LayoutPolicy, expanded_boxes
from linguafloat.document_pdf import append_bilingual
from linguafloat.document_quantities import assess, plain
from linguafloat.document_references import (
    pdf_boundary,
    reference_after_end,
    reference_boxes,
    reference_page_only,
)
from linguafloat.document_scientific import (
    _split_decimal_head,
    _split_decimal_prefix,
    translate_formula_segments,
)


# ---------------------------------------------------------------------------
# B1: Rotated pages (90 / 180 / 270) side-by-side bilingual + mark_pdf
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("rot", [90, 180, 270])
def test_b1_bilingual_rotated_pages_unclipped(rot):
    """Side-by-side bilingual panels for 90/180/270 rotated pages must keep full display text."""
    with fitz.open() as src, fitz.open() as frag, fitz.open() as dual:
        for doc, marker in ((src, f"ORIG_{rot}"), (frag, f"TRANS_{rot}")):
            page = doc.new_page(width=400, height=700)
            page.insert_text((30, 40), f"{marker}_LEFT", fontsize=12)
            page.insert_text((30, 660), f"{marker}_FAR", fontsize=12)
            page.set_rotation(rot)
        # Re-open from bytes so PyMuPDF finalizes rotated display boxes identically to real PDFs.
        src_bytes, frag_bytes = src.tobytes(), frag.tobytes()
    with fitz.open(stream=src_bytes, filetype="pdf") as src2, \
            fitz.open(stream=frag_bytes, filetype="pdf") as frag2, \
            fitz.open() as dual:
        append_bilingual(dual, src2, 0, frag2, "side_by_side")
        sheet = dual[0]
        text = sheet.get_text()
        assert f"ORIG_{rot}_LEFT" in text
        assert f"ORIG_{rot}_FAR" in text
        assert f"TRANS_{rot}_LEFT" in text
        assert f"TRANS_{rot}_FAR" in text
        # Verify sheet width accommodates both rotated display widths + 20pt gap.
        expected_w = src2[0].rect.width + frag2[0].rect.width + 20
        assert abs(sheet.rect.width - expected_w) < 1.0


def test_b1_bilingual_unrotated_control():
    """Unrotated (0 deg) pages continue working identically."""
    with fitz.open() as src, fitz.open() as frag, fitz.open() as dual:
        src.new_page(width=300, height=400).insert_text((20, 40), "SOURCE_0", fontsize=11)
        frag.new_page(width=300, height=400).insert_text((20, 40), "TARGET_0", fontsize=11)
        append_bilingual(dual, src, 0, frag, "side_by_side")
        text = dual[0].get_text()
        assert "SOURCE_0" in text and "TARGET_0" in text


def test_b1_mark_pdf_rotated_top_left_region():
    """mark_pdf must derotate top-left display regions on rot=90 pages instead of clipping at 612."""
    with fitz.open() as doc:
        p = doc.new_page(width=400, height=700)
        p.set_rotation(90)
        raw = doc.tobytes()
    with fitz.open(stream=raw, filetype="pdf") as doc:
        page = doc[0]
        assert page.rect.width == 700 and page.rect.height == 400
        # Region near the far right (x=620..680) of the 700x400 rotated display page
        region = {"box": [620.0, 100.0, 680.0, 150.0], "coordinates": "top-left", "status": "untranslated"}
        mark_pdf(page, [region], 0)
        assert region.get("marked") is True
        assert region.get("outline_segments", 0) > 0
        assert page.rotation == 90


# ---------------------------------------------------------------------------
# B2: Graphic-adjacent caption protection (redaction clearance)
# ---------------------------------------------------------------------------

def test_b2_expanded_boxes_and_safe_placement_respect_redaction_clearance():
    """Caption boxes adjacent to a graphic_source table must not expand or place glyphs into redaction margin."""
    from babeldoc.format.pdf.document_il import Box

    page_box = (0.0, 0.0, 612.0, 792.0)
    # Table redaction rect top is y2 = 688.6 (matches RMP P16 Table I).
    redaction_boxes = [(50.0, 452.6, 561.6, 688.6)]
    # Caption sits 2.2pt above the table: y = 690.8..740.0.
    caption_box = Box(52.0, 690.8, 560.0, 740.0)

    cands = list(expanded_boxes(caption_box, redaction_boxes, page_box, redaction_boxes=redaction_boxes))
    # Original box is yielded first, but downward expansions (y < 690.8) must be rejected.
    assert all(c.y >= 690.8 - 1e-6 for c in cands)

    # A glyph whose bottom reaches 689.5 (only 0.9pt above 688.6, within 2.2pt descent margin) must be rejected.
    too_close_unit = SimpleNamespace(box=Box(60.0, 689.5, 68.0, 697.5), unicode="O", is_space=False, font=None)
    assert LayoutPolicy.safe_placement(
        [too_close_unit], (52.0, 690.8, 560.0, 740.0), redaction_boxes, page_box, redaction_boxes=redaction_boxes
    ) is False

    # A glyph cleanly above 688.6 + 2.2 = 690.8 (e.g. y = 691.5) must be accepted.
    safe_unit = SimpleNamespace(box=Box(60.0, 691.5, 68.0, 699.5), unicode="O", is_space=False, font=None)
    assert LayoutPolicy.safe_placement(
        [safe_unit], (52.0, 690.8, 560.0, 740.0), redaction_boxes, page_box, redaction_boxes=redaction_boxes
    ) is True


# ---------------------------------------------------------------------------
# B3: Cross-formula decimal boundaries (styled prefix & leading .digits)
# ---------------------------------------------------------------------------

def test_b3_split_styled_decimal_prefix_and_head():
    """<style>-wrapped trailing '2.' and leading '.<style>113 </style>' must both lock cleanly."""
    # Trailing styled digit + dot (RMP P30)
    lead, tail = _split_decimal_prefix("value is <style id='12'>2</style>.")
    assert lead == "value is "
    assert tail == "<style id='12'>2</style>."

    # Leading dot + styled digits (RMP P28: αSH = 0 | .<style id='18'>113 </style>for Au)
    head, rest = _split_decimal_head(".<style id='18'>113 </style>for Au at 295 K")
    assert head == ".<style id='18'>113 </style>"
    assert rest == "for Au at 295 K"

    # Negative control: ordinary sentence period before prose must NOT be treated as decimal head!
    head2, rest2 = _split_decimal_head(". For Au at 295 K")
    assert head2 == "" and rest2 == ". For Au at 295 K"

    # Negative control: plain English sentence ending with period must NOT split as decimal prefix!
    lead3, tail3 = _split_decimal_prefix("See Section 2.")
    assert lead3 == "See Section " and tail3 == "2."  # locked only when adjacent to digit-starting formula
    lead4, tail4 = _split_decimal_prefix("This is a sentence.")
    assert lead4 == "This is a sentence." and tail4 == ""


def test_b3_translate_formula_segments_locks_styled_decimal_continuations():
    """Segment repair must preserve styled leading .113 and trailing <style>8</style>. without rejection."""
    from babeldoc.format.pdf.document_il.midend.il_translator import FormulaPlaceholder

    def make_formula(placeholder, text):
        return FormulaPlaceholder(
            formula=SimpleNamespace(
                pdf_character=[SimpleNamespace(char_unicode=c) for c in text],
                y_offset=0,
                is_corner_mark=False,
            ),
            placeholder_id=0,
            placeholder=placeholder,
            regex_pattern=placeholder,
        )

    class StubTranslator:
        retries = 0
        job = SimpleNamespace(target="zh-Hans")

        def __init__(self, mapping):
            self.mapping = mapping

        def messages(self, text):
            return [{"role": "system", "content": ""}, {"role": "user", "content": text}]

        def request(self, messages, **kwargs):
            payload = json.loads(messages[-1]["content"])["fragments"]
            return json.dumps(
                [{"id": item["id"], "output": self.mapping.get(item["input"].strip(), item["input"])} for item in payload],
                ensure_ascii=False,
            )

    # Case 1 (RMP P28): formula ends with digit '0', next segment starts with '.<style id="18">113 </style>for Au'
    ph0 = make_formula("{v0}", "αSH = 0")
    ti = SimpleNamespace(
        unicode="Seki deduced {v0}.<style id='18'>113 </style>for Au at 295 K.",
        placeholders=[ph0],
    )
    out = translate_formula_segments(ti, StubTranslator({"Seki deduced": "Seki 推导出", "for Au at 295 K.": "在 295 K 下对 Au 而言。"}), whole_sentences=False)
    assert "{v0}.<style id='18'>113 </style>" in out
    assert "在 295 K 下对 Au 而言。" in out

    # Case 2 (RMP P30): segment ends with '<style id="12">2</style>.' before formula starting with digit '5'
    ph1 = make_formula("{v1}", "5 × 10^3")
    ti2 = SimpleNamespace(
        unicode="The value is <style id='12'>2</style>.{v1} in Pt.",
        placeholders=[ph1],
    )
    out2 = translate_formula_segments(ti2, StubTranslator({"The value is": "该数值为", "in Pt.": "在 Pt 中。"}), whole_sentences=False)
    assert "<style id='12'>2</style>.{v1}" in out2

    # P1-1 regression controls: open <style> tags split & re-merged without breaking validate_styles,
    # spaces after new <style> tags not stolen, nested </style></style> clean, and .12,13 citations untouched.
    from linguafloat.document_richtext import validate_styles

    # (a) Open style wrapping prose + trailing decimal
    ti_a = SimpleNamespace(unicode="<style id='1'>Value is 8.</style>{v1} in Pt.", placeholders=[ph1])
    out_a = translate_formula_segments(
        ti_a, StubTranslator({"<style id='1'>Value is </style>": "<style id='1'>该值为 </style>", "in Pt.": "在 Pt 中。"}),
        whole_sentences=False,
    )
    assert out_a == "<style id='1'>该值为 8.</style>{v1}在 Pt 中。" or "8.</style>{v1}" in out_a
    assert validate_styles(ti_a, out_a)

    # (b) Open style wrapping leading decimal + prose
    ti_b = SimpleNamespace(unicode="Seki deduced {v0}<style id='1'>.113 for Au</style>.", placeholders=[ph0])
    out_b = translate_formula_segments(
        ti_b, StubTranslator({"Seki deduced": "Seki 推导出", "<style id='1'>for Au</style>.": "<style id='1'>对 Au</style>。"}),
        whole_sentences=False,
    )
    assert "<style id='1'>.113 对 Au</style>" in out_b
    assert validate_styles(ti_b, out_b)

    # (c) Space inside a NEW <style id='2'> must not be stolen into fixed_head
    head_c, rest_c = _split_decimal_head(".113<style id='2'> for Au</style>")
    assert head_c == ".113" and rest_c == "<style id='2'> for Au</style>"

    # (d) Nested closing style tags leave zero empty shells
    lead_d, tail_d = _split_decimal_prefix("<style id='1'><style id='2'>Value </style></style>8.")
    assert "<style id='1'></style>" not in lead_d and tail_d == "8."

    # (e) Superscript citation list '.12,13' must NOT be split as a decimal head
    head_e, rest_e = _split_decimal_head(".<style id='5'>12,13</style> Next sentence.")
    assert head_e == "" and rest_e == ".<style id='5'>12,13</style> Next sentence."


# ---------------------------------------------------------------------------
# B4: Dimension tokens (1D-4D / 一维-四维) with negative controls
# ---------------------------------------------------------------------------

def test_b4_dimension_normalization_and_negative_controls():
    """1D-4D must match 一维-四维, while 3d orbitals, 1 d days, Fig. 1D, 第一维度 must NOT be corrupted."""
    # Positive: 1D <-> 一维 and Chinese-adjacent （3D模型）
    assert not assess("a quasi-1D Fermi surface", "一个准一维费米面")[0]
    assert not assess("in a 3D model", "在（3D模型）中")[0]
    assert not assess("a 2D electron gas and 1D chain", "二维电子气和一维链")[0]
    assert "__DIM_ONE__" in plain("quasi-1D system")
    assert "__DIM_ONE__" in plain("准一维体系")
    assert "__DIM_THREE__" in plain("（3D模型）")

    # Negative controls: must NOT normalize to __DIM_*__
    assert "__DIM_" not in plain("3d orbital electrons in Fe")
    assert "__DIM_" not in plain("4d transition metals")
    assert "__DIM_" not in plain("incubated for 1 d at room temperature")
    assert "__DIM_" not in plain("shown in Fig. 1D and Panel 2D")
    assert "__DIM_" not in plain("如图 2d 所示，以及扩展数据图 2d 和图2d")
    assert not assess("as shown in Fig. 2d", "如图 2d 所示")[0]
    assert not assess("in Fig. 2d", "在图2d中")[0]
    # P1-3 regression controls: chained figure references, days duration, and Debye '1.2D'
    assert not assess("Fig. 2a and 2d", "图 2a 和图 2d")[0]
    assert not assess("Figs. 1D and 2D", "图 1D 和图 2D")[0]
    assert "__DIM_" not in plain("Fig. 2a-2d") and "__DIM_" not in plain("图 2a 至图 2d")
    assert not assess("Fig. 2a–2d", "图 2a 至图 2d")[0]
    assert not assess("treated for 2d", "处理 2 天")[0]
    assert "__DIM_" not in plain("dipole moment 1.2D")
    assert "__DIM_" not in plain("这是第一维度和统一维度的分析")


# ---------------------------------------------------------------------------
# B5 & B6: Single right-column reference + multi-section References
# ---------------------------------------------------------------------------

def _make_two_col_page(doc, left_lines, right_lines, *, width=595.0, height=790.0):
    page = doc.new_page(width=width, height=height)
    for y, text, size in left_lines:
        page.insert_text((40, y), text, fontsize=size)
    for y, text, size in right_lines:
        page.insert_text((310, y), text, fontsize=size)
    return page


def test_b5_b6_single_right_anchor_and_dual_references():
    """Nature-style single right-col 'References 1.' + Methods + 2nd 'References 49-59' + Acknowledgements."""
    with fitz.open() as doc:
        # Pages 1-4: body prose
        for idx in range(4):
            _make_two_col_page(
                doc,
                [(60 + i * 14, f"Main body paragraph line {idx}-{i} discussing altermagnetism.", 9) for i in range(40)],
                [(60 + i * 14, f"Right column body text {idx}-{i} describing ARPES measurements.", 9) for i in range(40)],
            )
        # Page 5 (index 4): left col body + bottom-right 'References' with SINGLE entry 1.
        _make_two_col_page(
            doc,
            [(60 + i * 14, f"Summary and outlook prose line {i} explaining KV2Se2O.", 9) for i in range(48)],
            [(60 + i * 14, f"Online content discussion line {i} before references.", 9) for i in range(40)]
            + [
                (695, "References", 10),
                (710, "1. Smejkal, L., Sinova, J. & Jungwirth, T. Beyond conventional", 8),
                (722, "ferromagnetism and antiferromagnetism. Phys. Rev. X 12, 031042 (2022).", 8),
            ],
        )
        # Page 6 (index 5): full references 2..4
        _make_two_col_page(
            doc,
            [
                (55, "2. Smejkal, L., Sinova, J. & Jungwirth, T. Emerging research", 8),
                (67, "landscape of altermagnetism. Phys. Rev. X 12, 040501 (2022).", 8),
                (85, "3. Krempasky, J. et al. Altermagnetic lifting of Kramers spin", 8),
                (97, "degeneracy. Nature 626, 517-522 (2024).", 8),
            ],
            [
                (55, "4. Lee, S. et al. Broken Kramers degeneracy in altermagnetic MnTe.", 8),
                (67, "Phys. Rev. Lett. 132, 036702 (2024).", 8),
            ],
        )
        # Page 7 (index 6): Methods at top-left, then 2nd References 5..6 at bottom-right
        _make_two_col_page(
            doc,
            [(55, "Methods", 11)]
            + [(75 + i * 14, f"Sample growth and experimental details line {i} for crystals.", 9) for i in range(45)],
            [(55 + i * 14, f"DFT calculation parameters and neutron scattering line {i}.", 9) for i in range(38)]
            + [
                (640, "References", 10),
                (655, "5. Ohama, T., Yasuoka, H., Isobe, M. & Ueda, Y. Mixed valency", 8),
                (667, "in layered vanadates. Phys. Rev. B 59, 3299-3302 (1999).", 8),
                (685, "6. Kresse, G. & Furthmuller, J. Efficient iterative schemes for", 8),
                (697, "ab initio total-energy calculations. Phys. Rev. B 54, 11169 (1996).", 8),
            ],
        )
        # Page 8 (index 7): refs 7..8 at top-left, then Acknowledgements & Author contributions
        _make_two_col_page(
            doc,
            [
                (55, "7. Perdew, J. P., Burke, K. & Ernzerhof, M. Generalized gradient", 8),
                (67, "approximation made simple. Phys. Rev. Lett. 77, 3865-3868 (1996).", 8),
                (85, "8. Ku, W., Berlijn, T. & Lee, C.-C. Unfolding first-principles band", 8),
                (97, "structures. Phys. Rev. Lett. 104, 216401 (2010).", 8),
                (140, "Acknowledgements", 11),
                (160, "We thank our colleagues for helpful discussions and support.", 9),
            ],
            [
                (55, "Author contributions", 11),
                (75, "All authors contributed to the measurements and manuscript.", 9),
            ],
        )
        raw = doc.tobytes()

    with fitz.open(stream=raw, filetype="pdf") as pdf:
        boundary = pdf_boundary(pdf, JobControl(), lambda e: None)
        assert boundary is not None
        assert boundary["policy"] == "bibliography-only-v4"
        # B5: Page 5 must NOT fall into uncertain_pages!
        assert boundary["uncertain_pages"] == []
        assert boundary["page"] == 4 and boundary["column"] == "right"
        # B6: Both References sections captured!
        assert len(boundary["sections"]) == 2
        assert reference_page_only(boundary, 5) is True
        assert reference_page_only(boundary, 6) is False
        assert reference_page_only(boundary, 7) is False
        # P7 bottom-right refs protected; P7 Methods top-left NOT protected.
        p7_boxes = reference_boxes(boundary, 6)
        assert any(b[0] > 280 and b[1] > 600 for b in p7_boxes)
        assert not any(b[0] < 100 and b[1] <= 80 and b[3] >= 80 for b in p7_boxes)
        # P8 refs 7-8 protected; Acknowledgements (y=160) & Author contributions NOT protected!
        p8_boxes = reference_boxes(boundary, 7)
        assert any(b[2] < 320 and b[3] < 145 for b in p8_boxes)
        assert reference_after_end(boundary, 7, [40, 160, 260, 175]) is True
        assert reference_after_end(boundary, 7, [40, 60, 260, 75]) is False


def test_b5_negative_control_equation_not_single_reference():
    """A page with 'References' followed by an equation '(1)' and non-citation next page must NOT match B5."""
    with fitz.open() as doc:
        _make_two_col_page(
            doc,
            [(60 + i * 14, f"Body text line {i} discussing mathematical equations.", 9) for i in range(45)],
            [(60 + i * 14, f"More equations and definitions in right column {i}.", 9) for i in range(40)]
            + [(695, "References", 10), (710, "(1) E = mc^2 is an equation, not a citation", 9)],
        )
        _make_two_col_page(
            doc,
            [(60, "(2) F = ma is another equation.", 9), (80, "Ordinary prose continuation.", 9)],
            [],
        )
        raw = doc.tobytes()
    with fitz.open(stream=raw, filetype="pdf") as pdf:
        boundary = pdf_boundary(pdf, JobControl(), lambda e: None)
        assert boundary is None


# ---------------------------------------------------------------------------
# B7: TOC split_contents absorbs stray duplicate sibling paragraph
# ---------------------------------------------------------------------------

def test_b7_split_contents_absorbs_stray_leading_number_paragraph():
    """Detached sibling paragraph '4' overlapping a rebuilt TOC entry must be removed, not double-rendered."""
    from babeldoc.format.pdf.document_il import Box

    def mk_char(ch, x0, y0, x1, y1):
        return SimpleNamespace(char_unicode=ch, box=Box(x0, y0, x1, y1), xobj_id=-1)

    # 3 TOC rows in merged paragraph; row 1 starts at x=88, row 2 at x=88, row 3 at x=88
    words = [
        ("1.", (88.0, 731.0, 95.0, 740.0)), ("Intrinsic", (98.0, 731.0, 140.0, 740.0)),
        ("mechanism", (143.0, 731.0, 195.0, 740.0)), ("1222", (275.0, 731.0, 297.0, 740.0)),
        ("2.", (88.0, 720.0, 95.0, 729.0)), ("Skew-scattering", (98.0, 720.0, 170.0, 729.0)),
        ("mechanism", (173.0, 720.0, 225.0, 729.0)), ("1223", (275.0, 720.0, 297.0, 729.0)),
        ("4.", (88.0, 698.8, 95.0, 707.8)), ("Cancellation", (98.0, 698.8, 160.0, 707.8)),
        ("of", (163.0, 698.8, 173.0, 707.8)), ("mechanisms", (176.0, 698.8, 235.0, 707.8)),
        ("1225", (275.0, 698.8, 297.0, 707.8)),
    ]
    page_numbers = {
        1222: "intrinsicmechanism",
        1223: "skewscatteringmechanism",
        1225: "cancellationofmechanisms",
    }

    def mk_run(text, y0, y1):
        chars = [mk_char(c, 88.0 + i * 4.0, y0, 92.0 + i * 4.0, y1) for i, c in enumerate(text)]
        return SimpleNamespace(
            pdf_line=SimpleNamespace(pdf_character=chars, box=Box(88.0, y0, 297.0, y1)),
            pdf_same_style_characters=None,
            pdf_formula=None,
            pdf_character=None,
            pdf_same_style_unicode_characters=None,
        )

    merged_toc = SimpleNamespace(
        box=Box(88.0, 698.8, 297.0, 740.0),
        vertical=False,
        xobj_id=-1,
        debug_id="tocP",
        first_line_indent=False,
        unicode="1. Intrinsic mechanism 1222 2. Skew-scattering mechanism 1223 4. Cancellation of mechanisms 1225",
        pdf_paragraph_composition=[
            mk_run("1. Intrinsic mechanism 1222", 731.0, 740.0),
            mk_run("2. Skew-scattering mechanism 1223", 720.0, 729.0),
            mk_run(". Cancellation of mechanisms 1225", 698.8, 707.8),
        ],
    )
    # Stray detached sibling paragraph containing only '4' (exact RMP P2 B7 bug!)
    stray_4 = SimpleNamespace(
        box=Box(88.2, 703.7, 92.3, 705.7),
        vertical=False,
        xobj_id=-1,
        debug_id="VVBpQ",
        unicode="4",
        pdf_paragraph_composition=[],
    )
    # Negative control: an unrelated folio '1214' outside TOC frames must NOT be removed!
    folio_1214 = SimpleNamespace(
        box=Box(52.0, 760.0, 68.0, 768.0),
        vertical=False,
        xobj_id=-1,
        debug_id="folio",
        unicode="1214",
        pdf_paragraph_composition=[],
    )

    page = SimpleNamespace(
        cropbox=SimpleNamespace(box=Box(0.0, 0.0, 612.0, 792.0)),
        pdf_paragraph=[stray_4, merged_toc, folio_1214],
        pdf_character=[],
    )
    changes = split_contents(page, words, page_numbers)
    texts = [p.unicode for p in page.pdf_paragraph]
    assert "4" not in texts
    assert "1214" in texts
    assert any("4. Cancellation of mechanisms 1225" in t for t in texts)
    assert any(c["kind"] == "contents_absorbed_duplicate" for c in changes)
