"""Offline Batch 2 contracts. No translator, model downloads or writable cache."""
import hashlib
import io
import json
from pathlib import Path
import sqlite3

import numpy as np
from PIL import Image
import pymupdf as fitz
import pytest

from linguafloat.document_scan_ir import ScanPageIR, render_transparent_crop
from linguafloat.document_scan_perception import LocalOnnxPerception, ScanPerceptionBackend


@pytest.fixture
def page():
    with fitz.open() as doc:
        yield doc.new_page(width=600, height=800)


def line(text, x, y, right, h=10, **extra):
    return dict(text=text, box=[x, y, right, y+h], confidence=.96, horizontal=True, **extra)


def area(label, *box):
    return dict(label=label, box=box, confidence=.93)


def extract(page, lines, areas=(), **kw):
    backend: ScanPerceptionBackend = LocalOnnxPerception()
    ir = backend.extract_page(page, lines, list(areas), **kw)
    assert [b.reading_order for b in ir.blocks] == list(range(len(ir.blocks)))
    assert len({b.id for b in ir.blocks}) == len(ir.blocks)
    assert ScanPageIR.from_dict(json.loads(json.dumps(ir.to_dict()))) == ir
    return ir


def test_mixed_columns_include_short_abstract_tail_and_bottom_plate(page):
    lines = [line("Title of this paper", 120, 40, 480),
             line("Abstract opening", 90, 70, 510), line("and end.", 90, 82, 210),
             line("Left first.", 40, 130, 282), line("Left last.", 40, 270, 280),
             line("Right first.", 320, 129, 560), line("Right last.", 320, 268, 560),
             line("Figure 1. Full width", 60, 500, 540)]
    areas = [area("title", 119, 39, 481, 51), area("plain text", 89, 69, 511, 94),
             area("figure", 51, 330, 549, 490)]
    ir = extract(page, lines[::-1], areas, page_number=6)
    assert len(ir.columns) == 2
    assert [b.column_index for b in ir.blocks] == [-1, -1, 0, 0, 1, 1, -1, -1]
    assert [b.source_text for b in ir.blocks] == [
        "Title of this paper", "Abstract opening and end.", "Left first.", "Left last.",
        "Right first.", "Right last.", "", "Figure 1. Full width"]
    assert ir.blocks[0].id == "P7-B01" and ir.blocks[0].kind == "title"
    assert ir.blocks[-2].preserved and ir.blocks[-2].crop_png.startswith(b"\x89PNG")


def test_protection_and_reference_only(page):
    lines = [line("Journal", 40, 43, 115), line("12", 500, 778, 520),
             line("Actual prose.", 40, 100, 278), line("Smith et al.", 315, 100, 556)]
    refs = [(310, 80, 570, 700)]
    ir = extract(page, lines, [area("abandon", 39, 42, 116, 54)], reference_boxes=refs)
    assert [(b.kind, b.preserved) for b in ir.blocks] == [
        ("header_footer", True), ("paragraph", False),
        ("reference_block", True), ("header_footer", True)]
    assert not ir.is_reference_only
    assert extract(page, lines[1:2]+lines[3:], reference_boxes=refs).is_reference_only
    assert not extract(page, []).is_reference_only


@pytest.mark.parametrize("prefix", ["TABLE VII.", "TABLE VIII", "Table 1.", "Fig. 1.", "FIG. 11."])
def test_caption_survives_overlapping_plate_and_adjacent_number(page, prefix):
    lines = [line(f"{prefix} A long caption", 50, 130, 535),
             line("with a continuation.", 50, 142, 270),
             line("Fig. 12. Next panel.", 50, 154, 335), line("cell", 100, 190, 170)]
    ir = extract(page, lines, [area("table", 45, 128, 550, 320)])
    first, second, table = ir.blocks
    assert first.kind == second.kind == "caption"
    assert first.source_text == prefix + " A long caption with a continuation."
    assert table.preserved and table.kind == "table" and table.box[1] >= 164
    assert table.evidence["ocr_line_count"] == 1
    assert table.evidence["ocr_boxes"] == [[100, 190, 170, 200]]
    assert Image.open(io.BytesIO(table.crop_png)).mode == "RGB"


def test_numbered_display_and_prose_citation(page):
    lines = [line("We used Eq. (13)", 50, 70, 550),
             line("E = mc²", 265, 130, 330), line("(44a)", 510, 130, 543),
             line("ω = cq                  (13)", 234, 175, 540)]
    ir = extract(page, lines, [area("isolate_formula", 180, 215, 400, 250)])
    assert [b.kind for b in ir.blocks] == ["paragraph"] + ["display_equation"]*3
    assert all(b.preserved and b.crop_png for b in ir.blocks[1:])
    assert ir.blocks[1].box[2] >= 543


def test_toc_split_wrapped_and_separate_numbers_without_eating_prose(page):
    lines = [line("CONTENTS", 50, 55, 145), line("I. Introduction ...... 3", 50, 85, 550),
             line("A. A wrapped", 66, 98, 180), line("description", 78, 110, 160),
             line("12", 531, 109, 550), line("1. Results  15", 83, 122, 550),
             line("II. Discussion", 50, 180, 190), line("Data from 1998", 50, 201, 230)]
    ir = extract(page, lines)
    assert len(ir.columns) == 1
    assert [(b.source_text, b.toc_page_num, b.toc_indent_level)
            for b in ir.blocks if b.kind == "toc_entry"] == [
                ("I. Introduction", "3", 0), ("A. A wrapped description", "12", 1),
                ("1. Results", "15", 2)]


def test_transparency_trimming_and_dpi(page):
    page.draw_rect(page.rect, fill=(.94, .94, .94), color=None)
    page.insert_text((100, 110), "T", fontsize=12)
    png, w, h = render_transparent_crop(page, (75, 80, 140, 121))
    im = Image.open(io.BytesIO(png))
    assert im.mode == "RGBA" and im.info["dpi"][0] == pytest.approx(300, abs=.1)
    pixels = np.asarray(im)
    assert pixels[0, 0, 3] == 0 and pixels[:, :, 3].max() == 255
    assert pixels[pixels[:, :, 3] == 255, :3].max() < 40
    assert 5 < w < 12 and 6 < h < 12
    assert w == pytest.approx(im.width * 72 / 300)


def printed(page, text, y, *, words=False):
    page.insert_text((45, y+10), text, fontsize=10)
    right = 45+fitz.get_text_length(text, fontsize=10)
    result = line(text, 45, y, right, 12)
    if words:
        result["words"] = [dict(text=w[4], box=w[:4]) for w in page.get_text("words")
                           if abs(w[1]-y) < 2]
    return result


@pytest.mark.parametrize("words", [True, False])
def test_math_does_not_fragment_paragraph_or_capture_words(page, words):
    lines = [printed(page, "The transition and the transi-", 105),
             printed(page, "tion at T_N with ratio T/T_N and T/TN", 119, words=words),
             printed(page, "are measured in ordinary English words.", 133)]
    ir = extract(page, lines)
    block, = ir.blocks
    assert block.source_text == ("The transition and the transition at [MATH_001] with ratio "
                                 "[MATH_002] and [MATH_003] are measured in ordinary English words.")
    assert [m.raw_ocr for m in block.inline_maths] == ["T_N", "T/T_N", "T/TN"]
    assert block.evidence["ocr_line_count"] == 3
    for m in block.inline_maths:
        assert m.width_pt == pytest.approx(fitz.get_text_length(m.raw_ocr, fontsize=10), abs=2)
        assert Image.open(io.BytesIO(m.png_bytes)).mode == "RGBA"


@pytest.mark.parametrize("formula", ["3d^4 4s^2", "χ_0(q)", "ω = cq", "⟨μ⟩ = μ_0/√2",
                                      "○", "●", "□", "■", "△", "▲", "≤",
                                      "√2", "∂p", "ω =2πf", "2TN"])
def test_expression_is_one_span(page, formula):
    # Use a drawn witness for glyphs outside the built-in Helvetica encoding.
    page.draw_rect((130, 100, 145, 109), color=(0, 0, 0))
    item = line("Observe "+formula+" here.", 50, 99, 175, 12,
                words=[dict(text=formula, box=(129, 99, 146, 111))])
    block, = extract(page, [item]).blocks
    assert block.source_text == "Observe [MATH_001] here."
    math, = block.inline_maths
    assert math.raw_ocr == formula and math.width_pt > 14


@pytest.mark.parametrize("scale", [1, 300/72])
def test_detector_rgb_pixels_and_false_positive_control(page, scale):
    item = printed(page, "Observe q here.", 110, words=True)
    def detector(rgb):
        assert rgb.shape == (3334, 2500, 3)
        return [tuple(v*scale for v in w["box"]) for w in item["words"][:2]]
    b, = extract(page, [item], mfd_detector=detector).blocks
    assert b.source_text == "Observe [MATH_001] here."
    assert b.inline_maths[0].raw_ocr == "q"


def test_unreported_subscript_below_line_is_in_crop(page):
    page.insert_text((90, 120), "T", fontsize=11)
    page.insert_text((97, 123), "N", fontsize=7)
    item = line("near TN", 60, 111, 103, 9, words=[dict(text="TN", box=(90, 111, 103, 120))])
    b, = extract(page, [item]).blocks
    m, = b.inline_maths
    assert m.box[3] >= 122.8 and m.width_pt >= 11
    assert 2 < m.baseline_offset_pt < 4


PDF = Path("D:/翻译测试资料/bug/Spin-density-wave antiferromagnetism in chromium(2).pdf")
DB = Path("D:/翻译测试资料/bug_v0355_full/Spin-density-wave_Cr/store.sqlite3")


@pytest.mark.skipif(not (PDF.is_file() and DB.is_file()), reason="private offline fixture unavailable")
def test_original_scan_cached_inputs():
    digest = hashlib.sha256(PDF.read_bytes()).hexdigest()
    pages = {}
    with fitz.open(PDF) as doc:
        db = sqlite3.connect(DB.as_uri()+"?mode=ro&immutable=1", uri=True)
        try:
            for n in (1, 2, 11, 39):
                key = f"strict-scan-input-v2:{digest}:{n-1}:%"
                row = db.execute("SELECT value FROM cache WHERE key LIKE ? ORDER BY key DESC", (key,)).fetchone()
                assert row, key
                data = json.loads(row[0])
                ir = extract(doc[n-1], data["lines"], data["areas"], page_number=n-1)
                assert len(ir.columns) == 2
                assert all(b.source_text or b.crop_png for b in ir.blocks)
                pages[n] = ir.blocks
        finally:
            db.close()
    contents = [b for b in pages[1] if b.kind == "toc_entry"]
    assert len(contents) == 55
    assert contents[0].evidence["ocr_line_count"] == 2
    assert contents[0].evidence["toc_page_box"][0] > 270
    assert contents[0].toc_page_num == "210" and contents[-1].toc_page_num == "276"
    assert all(b.toc_indent_level == 1 for b in contents if b.source_text.startswith(("C.", "D.")))
    assert all(b.toc_indent_level == 0 for b in contents if b.source_text.startswith(("I.", "V.")))
    assert not any(b.source_text.isdigit() and not b.preserved for b in pages[1])
    para, = [b for b in pages[2] if "The earliest experimental" in b.source_text]
    assert "Many other physical properties" in para.source_text and "Young's modulus" in para.source_text
    assert sum(m.raw_ocr == "TN" for m in para.inline_maths) >= 2
    assert any(m.raw_ocr == "T" and m.baseline_offset_pt > 1 for m in para.inline_maths)
    cap, = [b for b in pages[11] if b.source_text.startswith("FIG. 11")]
    assert cap.kind == "caption" and "paramagnetic phase" in cap.source_text
    assert cap.evidence["ocr_line_count"] == 8
    assert any("respectively. Figure 57(a) shows" in b.source_text and b.kind == "paragraph"
               for b in pages[39])
    assert {"○", "●"} <= {m.raw_ocr for m in cap.inline_maths}
    ratios = [m for m in cap.inline_maths if m.raw_ocr.startswith("T/T")]
    assert len(ratios) == 2
    for m, x in zip(ratios, (101.5, 230)):
        assert m.box[0] < x < m.box[2] and m.box[3] > 373 and m.baseline_offset_pt > 1
    table_cap, = [b for b in pages[39] if b.source_text.startswith("TABLE VII.")]
    assert table_cap.kind == "caption" and table_cap.source_text.endswith("identified in Fig. 34.")
    assert any(b.kind == "table" and b.preserved and b.crop_png for b in pages[39])


def test_two_columns_without_layout_and_same_row_ocr_fragments(page):
    lines = [line("Our first", 50, 92, 119), line("line continues", 124, 91, 280),
             line("on the left.", 50, 104, 173), line("Right side", 320, 91, 553),
             line("continues.", 320, 103, 436)]
    ir = extract(page, lines[::-1])
    assert [(b.column_index, b.source_text) for b in ir.blocks] == [
        (0, "Our first line continues on the left."), (1, "Right side continues.")]


def test_data_number_is_not_a_contents_entry(page):
    ir = extract(page, [line("We measured", 60, 200, 134), line("123", 138, 200, 155),
                        line("specimens in total.", 160, 200, 300)])
    assert [b.source_text for b in ir.blocks] == ["We measured 123 specimens in total."]
    assert ir.blocks[0].kind == "paragraph"


def test_wrapped_caption_begins_outside_table_and_prose_refers_to_it(page):
    ir = extract(page, [line("Table IV. Values from", 60, 88, 500),
                        line("the second experiment.", 60, 100, 320),
                        line("cells", 66, 128, 130), line("Table IV shows our data.", 60, 255, 540)],
                 [area("table", 56, 99, 545, 245)])
    assert [b.kind for b in ir.blocks] == ["caption", "table", "paragraph"]
    assert ir.blocks[0].source_text.endswith("second experiment.")
    assert ir.blocks[1].box[1] >= 110


def test_detector_can_extend_beyond_symbol_rules_without_swallowing_prose(page):
    item = printed(page, "Compare x+y with ordinary text.", 120, words=True)

    def detect(rgb):
        return [tuple(v*300/72 for v in w["box"]) for w in item["words"][1:4]]

    b, = extract(page, [item], mfd_detector=detect).blocks
    assert b.source_text == "Compare [MATH_001] with ordinary text."
    assert [m.raw_ocr for m in b.inline_maths] == ["x+y"]


def test_blank_math_image_retains_text_and_reports_failure(page):
    b = extract(page, [line("Observe T_N here.", 50, 109, 160)])
    assert b.blocks[0].source_text == "Observe T_N here."
    assert b.diagnostics["unresolved_math"] == ["T_N"]
    assert b.blocks[0].evidence["unresolved_math"] == ["T_N"]


def test_page_wide_math_ids_across_paragraphs(page):
    lines = [printed(page, "The value at T_N.", 110), printed(page, "Next ratio T/TN.", 150)]
    ir = extract(page, lines)
    assert [m.id for b in ir.blocks for m in b.inline_maths] == ["[MATH_001]", "[MATH_002]"]


def test_vertical_table_notes_do_not_break_right_column_caption(page):
    lines = [line("Rotated note x = y", 100, 72, 112, 480),
             line("FIG. 5. A measurement", 320, 300, 550),
             line("at the next temperature.", 320, 312, 530)]
    ir = extract(page, lines, [area("table_footnote", 97, 70, 114, 554)])
    assert len(ir.columns) == 2
    note, caption = ir.blocks
    assert note.preserved and note.kind == "footnote" and note.column_index == 0
    assert caption.kind == "caption" and caption.source_text.endswith("temperature.")


def test_numbered_text_not_display_or_caption(page):
    lines = [line("We get x = 2 (13)", 40, 110, 530),
             line("Fig. 1 shows the result.", 40, 150, 520),
             line("Table XV and Fig. 74 show that", 40, 180, 520)]
    assert [b.kind for b in extract(page, lines).blocks] == ["paragraph"]*3


def test_ink_anchors_separate_adjacent_digits_and_keep_left_operand(page):
    # A proportionally estimated advance can land on the wrong side of a gap.
    page.insert_text((70, 120), "9", fontsize=10)
    page.draw_line((78, 114), (84, 120), width=.7)
    page.draw_line((78, 120), (84, 114), width=.7)
    page.insert_text((88, 120), "10", fontsize=10)
    page.insert_text((85, 160), "w =2pf", fontsize=10)
    ir = extract(page, [line("9× 10", 70, 111, 94), line("ω =2πf", 91, 151, 118)])
    times, equation = [b.inline_maths[0] for b in ir.blocks]
    assert 77 <= times.box[0] < 79 and 83 < times.box[2] <= 85
    assert equation.box[0] < 86 and equation.box[2] > 110
