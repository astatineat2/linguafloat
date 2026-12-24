"""OCR 漏字与下标拉平：按原图墨迹补回，不猜测、不误伤正常文字。"""
import hashlib
import json
from pathlib import Path
import sqlite3

import pymupdf as fitz
import pytest

from linguafloat.document_scan_layout import recover_unread_lines
from linguafloat.document_scan_perception import LocalOnnxPerception, _Ink, _SCALE, _SHORT_WORD

FONT = "tiro"


@pytest.fixture
def page():
    with fitz.open() as doc:
        yield doc.new_page(width=600, height=800)


def draw(page, pieces, y=120, x=50):
    """依次画出文字或图形；("draw", 函数) 画图形，("sub", 文字) 画下标。"""
    for piece in pieces:
        if isinstance(piece, str):
            page.insert_text((x, y), piece, fontname=FONT, fontsize=11)
            x += fitz.get_text_length(piece, FONT, 11)
        elif piece[0] == "sub":
            page.insert_text((x+.4, y+2.2), piece[1], fontname=FONT, fontsize=7.5)
            x += fitz.get_text_length(piece[1], FONT, 7.5)+.8
        elif piece[0] == "sup":
            page.insert_font(fontname="sym", fontfile="C:/Windows/Fonts/times.ttf")
            page.insert_text((x+.3, y-4), piece[1], fontname="sym", fontsize=7.5)
            x += fitz.Font(fontfile="C:/Windows/Fonts/times.ttf").text_length(piece[1], 7.5)+.6
        else:
            piece[1](page, x, y)
            x += 6
    return x


def square(page, x, y):
    page.draw_rect((x, y-6, x+5.5, y-.5), color=(0, 0, 0), width=.6)


def diamond(page, x, y):
    page.draw_polyline([(x+3, y-7), (x+5.5, y-3), (x+3, y+1), (x+.5, y-3), (x+3, y-7)], color=(0, 0, 0), width=.6)


def disc(page, x, y):
    page.draw_circle((x+3, y-3), 2.8, color=(0, 0, 0), fill=(0, 0, 0))


def read(page, text, right, y=120):
    ir = LocalOnnxPerception().extract_page(
        page, [dict(text=text, box=(50, y-9, right, y+3), confidence=.99)], [])
    block, = ir.blocks
    return block


@pytest.mark.parametrize("glyph,mark", [(square, "□"), (diamond, "\N{REPLACEMENT CHARACTER}"), (disc, "●")])
def test_glyph_missing_before_comma_is_cropped_whatever_its_shape(page, glyph, mark):
    right = draw(page, ["measured values; ", ("draw", glyph), ", results of the second experiment"])
    block = read(page, "measured values; , results of the second experiment", right)
    assert block.source_text == "measured values; [MATH_001], results of the second experiment"
    crop, = block.inline_maths
    assert crop.raw_ocr == mark
    assert 4 < crop.width_pt < 7.5 and 4 < crop.height_pt < 9.5


def test_glyph_missing_at_line_start(page):
    right = draw(page, [("draw", square), ", experimental values at room temperature"])
    block = read(page, ", experimental values at room temperature", right)
    assert block.source_text.startswith("[MATH_001], experimental")
    assert block.inline_maths[0].box[0] < 51


def test_symbol_missing_inside_prose_leaves_double_space(page):
    right = draw(page, ["with the nesting vector ", ("draw", diamond), " having approximately equal length"])
    block = read(page, "with the nesting vector  having approximately equal length", right)
    assert "vector [MATH_001] having" in block.source_text


def test_letter_before_missing_circle_is_not_taken_as_the_circle(page):
    right = draw(page, ["at length 2.881 A; ", ("draw", square), ", results of shock measurements"])
    block = read(page, "at length 2.881 A; , results of shock measurements", right)
    crop, = block.inline_maths
    # 裁到的必须是分号之后的符号，不能是前面的字母 A。
    assert crop.box[0] > 50+fitz.get_text_length("at length 2.881 A; ", FONT, 11)-1.5


@pytest.mark.parametrize("text", [
    "values of the first , second and third experiment",
    "values of the first  second and third experiment",
])
def test_spurious_space_without_ink_adds_nothing(page, text):
    right = draw(page, [" ".join(text.split()).replace(" ,", ",")])
    block = read(page, text, right)
    assert not block.inline_maths and "MATH" not in block.source_text


@pytest.mark.parametrize("ink, ocr, where", [
    (["in the soft mode (", ("draw", square), ") of the sample"], "in the soft mode () of the sample", "([MATH_001])"),
    (["in the soft mode (", ("draw", disc), " and dashed curve)"], "in the soft mode ( and dashed curve)",
     "[MATH_001] and"),
    (["with the experimental points ", ("draw", disc), ". Expansivity data"],
     "with the experimental points . Expansivity data", "points [MATH_001]."),
])
def test_marker_missing_inside_parentheses_or_before_period(page, ink, ocr, where):
    block = read(page, ocr, draw(page, ink))
    assert len(block.inline_maths) == 1 and where in block.source_text


@pytest.mark.parametrize("text", [
    "at the temperature ( TN) of the sample",
    "of the attenuation ( > 40 dB) in the sample",
    "with the experimental points . Expansivity data",
    "for the function f() of the sample",
])
def test_parenthesis_or_period_without_missing_ink_adds_no_marker(page, text):
    printed = text.replace("( ", "(").replace(" .", ".")
    block = read(page, text, draw(page, [printed]))
    assert "omitted_glyph" not in block.evidence.get("math_sources", ())


@pytest.mark.parametrize("ink, ocr, expected", [
    (["value of 1.15 at 10", ("sup", "5"), " in the sample"], "value of 1.15 at 105 in the sample", "10⁵ in"),
    (["value of 1.15 at 10", ("sup", "−14"), " in the sample"], "value of 1.15 at 10−14 in the sample", "10⁻¹⁴ in"),
    (["near 40 J mol", ("sup", "−1"), "K", ("sup", "−2"), ", in the sample"],
     "near 40 J mol−¹K−2, in the sample", "mol⁻¹K⁻², in"),
    (["a stress of 4 Nm", ("sup", "−2"), " in the sample"], "a stress of 4 Nm−2 in the sample", "Nm⁻² in"),
])
def test_flattened_exponent_becomes_superscript_text(page, ink, ocr, expected):
    block = read(page, ocr, draw(page, ink))
    assert expected in block.source_text and not block.inline_maths


def test_flattened_fraction_exponent_becomes_original_crop(page):
    right = draw(page, ["varies as (Ta-Tb)", ("sup", "1/2"), " in the sample"])
    block = read(page, "varies as (Ta-Tb)1/2 in the sample", right)
    assert "(Ta-Tb)[MATH_001] in" in block.source_text


@pytest.mark.parametrize("text", [
    "peak at the (100) position in the sample",
    "between 10-15 K and 105 K in the sample",
    "grown on Au(100), and sample A-6 in series",
])
def test_ordinary_numbers_are_never_raised(page, text):
    assert read(page, text, draw(page, [text])).source_text == text


def test_scan_font_keeps_superscripts_it_can_draw_with_fallback():
    from linguafloat.document_scan_reflow import _Font
    font = _Font(fitz.Font("china-s"), None, "速度为 10⁻⁵ m，S₃", [])
    assert font.text == "速度为 10⁻⁵ m，S₃"
    with fitz.open() as doc:
        page = doc.new_page()
        font.draw(page, 40, 60, font.text, 10, (0, 0, 0))
        assert "10⁻⁵" in page.get_text() and "S₃" in page.get_text()


def test_flattened_subscript_becomes_original_crop(page):
    right = draw(page, ["at the calculated S", ("sub", "calc"), " = 2.633 Au in zero pressure"])
    block = read(page, "at the calculated Scale = 2.633 Au in zero pressure", right)
    assert "Scale" not in block.source_text and "2.633" in block.source_text
    crop = next(m for m in block.inline_maths if m.raw_ocr == "Scale")
    expected = fitz.get_text_length("S", FONT, 11)+fitz.get_text_length("calc", FONT, 7.5)
    # 最后的 c 也要在裁片里。
    assert crop.width_pt > expected-1.5


@pytest.mark.parametrize("word", ["Scale", "Early", "by", "gyp"])
def test_ordinary_words_before_equals_stay_text(page, word):
    text = f"the printed value of {word} = 2.633 in our data"
    block = read(page, text, draw(page, [text]))
    assert word in block.source_text


def test_previous_line_ink_does_not_enter_formula(page):
    draw(page, ["where S", ("sub", "exp"), " is"], y=109, x=22)
    right = draw(page, ["a = 2.881 in the lattice"], y=120)
    block = read(page, "a = 2.881 in the lattice", right)
    assert block.inline_maths[0].box[1] > 111


def test_accent_dropped_by_ocr_is_kept_in_original_crop(page):
    right = draw(page, ["the correct Q in this printed sample"])
    x = 50+fitz.get_text_length("the correct ", FONT, 11)
    page.draw_line((x+2, 111.2), (x+6.5, 111.2), width=.8)
    block = read(page, "the correct Q in this printed sample", right)
    crop, = block.inline_maths
    assert crop.raw_ocr == "Q" and crop.box[1] < 111.5


def test_plain_capital_letter_stays_text(page):
    text = "the correct Q in this printed sample"
    assert read(page, text, draw(page, [text])).source_text == text


@pytest.mark.parametrize("sign", ["×", "±"])
def test_operator_crop_is_never_a_neighbouring_digit(page, sign):
    text = f"values near 1.45{sign}0.45 were found in the sample"
    block = read(page, text, draw(page, [text]))
    start = 50+fitz.get_text_length("values near 1.45", FONT, 11)
    for crop in block.inline_maths:
        assert start-.5 < (crop.box[0]+crop.box[2])/2 < start+fitz.get_text_length(sign, FONT, 11)+.5
    assert "1.45" in block.source_text and "0.45" in block.source_text


@pytest.mark.parametrize("formula", ["a = 2.884", "T = 311", "E = 79.8"])
def test_formula_crop_keeps_every_digit(page, formula):
    text = f"with the measured value {formula} in the sample"
    block = read(page, text, draw(page, [text]))
    if not block.inline_maths:
        assert formula in block.source_text
        return
    crop, = block.inline_maths
    assert crop.width_pt == pytest.approx(fitz.get_text_length(formula, FONT, 11), abs=1.5)


def test_number_is_not_cut_at_decimal_point(page):
    text = "with the moment µ=0.59µB in the sample"
    block = read(page, text, draw(page, [text]))
    assert "0.59" in block.source_text


def test_section_sign_with_number_stays_text(page):
    text = "See § 3.2 for the printed samples"
    assert read(page, text, draw(page, ["See § 3.2 for the printed samples"])).source_text == text


def test_short_line_misread_as_vertical_does_not_hide_paragraph(page):
    lines = [dict(text="Density of states of chromium after Laurent et al.,", box=(50, 111, 290, 123), confidence=.99),
             dict(text="1981).", box=(50, 124, 78, 136), confidence=.99, horizontal=False)]
    block, = LocalOnnxPerception().extract_page(page, lines, []).blocks
    assert not block.preserved and "1981)" in block.source_text


@pytest.mark.parametrize("label", ["plain text", "figure_caption"])
def test_reference_at_line_start_stays_in_its_sentence(page, label):
    lines = [dict(text="The resultant energy bands of the metal are shown in", box=(50, 111, 290, 122), confidence=.99),
             dict(text="Fig. 62 and are to be compared with the other bands.", box=(50, 123, 290, 134), confidence=.99)]
    areas = [dict(label=label, box=(48, 109, 292, 136), confidence=.98)]
    block, = LocalOnnxPerception().extract_page(page, lines, areas).blocks
    assert "shown in Fig. 62 and" in block.source_text
    assert block.kind == ("paragraph" if label == "plain text" else "caption")


def test_new_caption_below_finished_sentence_stays_separate(page):
    lines = [dict(text="The resultant energy bands of the metal are shown.", box=(50, 111, 290, 122), confidence=.99),
             dict(text="Fig. 62. Energy bands compared with the other bands.", box=(50, 123, 290, 134), confidence=.99)]
    areas = [dict(label="plain text", box=(48, 109, 292, 136), confidence=.98)]
    blocks = LocalOnnxPerception().extract_page(page, lines, areas).blocks
    assert [b.kind for b in blocks] == ["paragraph", "caption"]


def test_real_vertical_text_is_still_preserved(page):
    lines = [dict(text="Table of values", box=(50, 111, 62, 220), confidence=.99, horizontal=False)]
    block, = LocalOnnxPerception().extract_page(page, lines, []).blocks
    assert block.preserved


PDF = Path("D:/翻译测试资料/bug/Spin-density-wave antiferromagnetism in chromium(2).pdf")
DB = Path("D:/翻译测试资料/bug_v0361_b3_full75_2col/Spin-density-wave_Cr/store.sqlite3")


def serif(page, text, x, y=120, size=11):
    page.insert_font(fontname="sym", fontfile="C:/Windows/Fonts/times.ttf")
    page.insert_text((x, y), text, fontname="sym", fontsize=size)
    return x+fitz.Font(fontfile="C:/Windows/Fonts/times.ttf").text_length(text, size)


@pytest.mark.parametrize("ink,raws", [("δ", ["δ"]), ("8", [])])
def test_delta_misread_as_eight_is_told_apart_by_its_holes(page, ink, raws):
    right = serif(page, f"the third satellite at (0,0,3{ink}) had an intensity", 50)
    block = read(page, "the third satellite at (0,0,38) had an intensity", right)
    assert [m.raw_ocr for m in block.inline_maths] == raws
    assert ("38" in block.source_text) == (not raws)


def small_fraction(page, x, y=120):
    serif(page, "1", x+1, y-4.5, 6.5)
    page.draw_line((x+.4, y-3), (x+5, y-3), width=.5)
    serif(page, "2", x+1, y+2.6, 6.5)
    return x+5.6


def test_word_with_missing_stacked_fraction_is_cropped_whole(page):
    x = small_fraction(page, serif(page, "as it goes to zero exceeded (", 50))
    right = serif(page, "gB)N by a large factor", x)
    block = read(page, "as it goes to zero exceeded (gB)N by a large factor", right)
    crop, = block.inline_maths
    assert crop.raw_ocr == "(gB)N"
    assert crop.box[0] < x-8 and crop.box[2] > x+15
    assert block.source_text == f"as it goes to zero exceeded {crop.id} by a large factor"


def test_fraction_exponent_without_slash_is_cropped(page):
    x = serif(page, "the average moment (T)", 50)
    y = serif(page, "1/2", x+.5, 115.5, 7)
    right = serif(page, ", which we shall denote", y+.5)
    block = read(page, "the average moment (T)12, which we shall denote", right)
    assert [m.raw_ocr for m in block.inline_maths] == ["T", "1/2"]
    assert "12" not in block.source_text


def perpendicular(page, x, y=120):
    page.draw_line((x+3.5, y-7), (x+3.5, y-.4), width=.8)
    page.draw_line((x+.4, y-.4), (x+6.6, y-.4), width=.8)
    return x+7


def parallel(page, x, y=120):
    for dx in (1, 3):
        page.draw_line((x+dx, y-8), (x+dx, y+2), width=.6)
    return x+4


@pytest.mark.parametrize("glyph,ocr", [(perpendicular, "SlQ"), (perpendicular, "S1Q"), (parallel, "SQ")])
def test_perpendicular_and_parallel_words_are_cropped_whole(page, glyph, ocr):
    start = serif(page, "the longitudinal phase with ", 50)
    end = serif(page, "Q", glyph(page, serif(page, "S", start)))
    right = serif(page, "; there may be switching", end)
    text = f"the longitudinal phase with {ocr}; there may be switching"
    block = read(page, text, right)
    crop, = block.inline_maths
    assert crop.raw_ocr == ocr
    assert crop.box[0] == pytest.approx(start, abs=1.5) and crop.box[2] == pytest.approx(end, abs=1.5)
    assert block.source_text == f"the longitudinal phase with {crop.id}; there may be switching"


@pytest.mark.parametrize("text", ["all the SlQ and S1Q samples were still ill", "the ALL and HILL and II phases"])
def test_letters_l_and_digit_one_are_not_taken_as_relations(page, text):
    block = read(page, text, serif(page, text, 50))
    assert block.source_text == text


class LineReader:
    def __init__(self, confidence=.95):
        self.confidence, self.calls = confidence, []

    def recognize(self, page, *, positioned, clip, scale, single_line):
        self.calls.append(clip)
        return [dict(text="pears for large angles.", confidence=self.confidence, box=list(clip), horizontal=True)]


def column(page, texts):
    lines = []
    for i, text in enumerate(texts):
        y = 120+12*i
        right = serif(page, text, 50, y)
        lines.append(dict(text=text, box=[50, y-9, right, y+3], confidence=.99, horizontal=True))
    return lines, [dict(label="plain text", confidence=.9, box=[48, 108, 330, 126+12*len(texts)])]


@pytest.mark.parametrize("pieces,text,raw", [
    (["dependences up to about 5T", ("sub", "N"), " are shown here"], "dependences up to about 5T are shown here", "5T"),
    (["sample. When H", ("sub", "c"), " is removed at some"], "sample. When He is removed at some", "He"),
    (["the phase below T", ("sub", "SF"), " is stable"], "the phase below TsF is stable", "TsF"),
    (["This ρ", ("sup", "1/3"), " potential has been used"], "This ρ1/3 potential has been used", "ρ1/3"),
])
def test_flattened_scripts_are_cropped_as_whole_words(page, pieces, text, raw):
    page.insert_font(fontname="sym", fontfile="C:/Windows/Fonts/times.ttf")
    if "ρ" in text:
        font, x = fitz.Font(fontfile="C:/Windows/Fonts/times.ttf"), 50
        for piece in pieces:
            words, size, rise = (piece, 11, 0) if isinstance(piece, str) else (piece[1], 7.5, 4)
            page.insert_text((x, 120-rise), words, fontname="sym", fontsize=size)
            x += font.text_length(words, size)
    else:
        x = draw(page, pieces)
    block = read(page, text, x)
    maths = [m for m in block.inline_maths if m.raw_ocr == raw]
    assert len(maths) == 1
    assert block.source_text == text.replace(raw, maths[0].id)


def test_ordinary_short_words_and_numbers_stay_text(page):
    text = "In 1986 He showed Cr alloys by Ando, Hosoya (Fig. 7) at 311 K"
    block = read(page, text, draw(page, [text]))
    assert block.source_text == text and not block.inline_maths


def test_word_run_together_with_prose_is_not_cropped(page):
    text = "curves at N1(and others) are shown here"
    block = read(page, text, draw(page, ["curves at N", ("sub", "1"), "(and others) are shown here"]))
    assert "(and" in block.source_text


@pytest.mark.parametrize("pieces,text,crop,rest", [
    # 短变量被读成普通单词；真正的标点留在正文里。
    (["the temperature T", ("sub", "N0"), " for zero field and"], "the temperature Tvo for zero field and", "Tvo", " for"),
    (["cohesive energy E", ("sub", "co"), ", and bulk modulus"], "cohesive energy Eco, and bulk modulus", "Eco", ", and"),
    (["elastic modulus C", ("sub", "11"), " in the phase"], "elastic modulus C11 in the phase", "C11", " in"),
    (["the state of single-Q", ("sub", "z"), " sample results"], "the state of single-Qz sample results", "Qz", " sample"),
    # 下标 1 被读成逗号。
    (["the amplitude S", ("sub", "1"), " of the wave varies"], "the amplitude S, of the wave varies", "S,", " of"),
    # 下标整体脱离主字母。
    (["somewhat larger value γ".replace("γ", "G"), ("sub", " TN"), " in the alloys"],
     "somewhat larger value G TN in the alloys", "G TN", " in"),
])
def test_变量的下标由墨迹决定(page, pieces, text, crop, rest):
    block = read(page, text, draw(page, pieces))
    assert crop in [m.raw_ocr for m in block.inline_maths]
    token = next(m.id for m in block.inline_maths if m.raw_ocr == crop)
    assert token+rest in block.source_text


@pytest.mark.parametrize("text", ["The first result, for Cr, was found in May and", "In Fig. 3, Mn, V, and Fe are shown by lines"])
def test_普通短词和逗号不受影响(page, text):
    block = read(page, text, draw(page, [text]))
    assert block.source_text == text and not block.inline_maths


def test_过高的识别框不影响下标判断(page):
    right = draw(page, ["jump at the temperature T", ("sub", "SF"), " in chromium"])
    ir = LocalOnnxPerception().extract_page(
        page, [dict(text="jump at the temperature TsF in chromium", box=(50, 104, right, 128), confidence=.99)], [])
    assert [m.raw_ocr for m in ir.blocks[0].inline_maths] == ["TsF"]


def test_同一行被切成两段时补回中间的墨迹(page):
    draw(page, ["wave vector of the state is ", ("draw", diamond), " and obtained a surface"])
    left = 50+fitz.get_text_length("wave vector of the state is", FONT, 11)
    start = left+fitz.get_text_length(" ", FONT, 11)+6+fitz.get_text_length(" ", FONT, 11)
    end = start+fitz.get_text_length("and obtained a surface", FONT, 11)
    ir = LocalOnnxPerception().extract_page(page, [
        dict(text="wave vector of the state is", box=(50, 111, left, 123), confidence=.99),
        dict(text="and obtained a surface", box=(start, 111, end, 123), confidence=.99)], [])
    assert [b.source_text for b in ir.blocks] == ["wave vector of the state is [MATH_001] and obtained a surface"]


def test_邻行的墨迹不进入裁片(page):
    right = draw(page, ["the amplitude T", ("sub", "SF"), " of the wave varies"])
    x = 50+fitz.get_text_length("the amplitude T", FONT, 11)
    page.draw_line((x, 126.5), (x+3, 126.5), width=1)
    crop, = read(page, "the amplitude TsF of the wave varies", right).inline_maths
    assert crop.box[3] < 125


@pytest.mark.parametrize("own,stray", [
    ([(0, 12, 20, 40), (22, 30, 30, 48)], [(40, 54, 50, 70)]),    # 下一行的上标
    ([(0, 12, 20, 40), (22, 30, 30, 48)], [(5, 0, 10, 9)]),       # 上一行的逗号
    ([(0, 24, 30, 28), (0, 33, 30, 36)], [(4, 42, 16, 60)]),      # ≃ 下方的数字
    ([(0, 12, 20, 40), (2, 2, 18, 8)], []),                       # Q̃ 的波浪号要留下
    ([(0, 41, 29, 45), (0, 48, 29, 51)], []),                     # 基线估高时等号仍是两横
])
def test_倾斜行的裁片只含本行墨迹(own, stray):
    ink = object.__new__(_Ink)
    ink.x = ink.y = 0
    ink.h, ink.base = 48., 40.
    parts = [(*p, 50) for p in own]
    assert ink.bounds(parts+[(*p, 50) for p in stray]) == ink.bounds(parts)
    assert ink.bounds(parts).y0*_SCALE == pytest.approx(min(p[1] for p in own))
    assert ink.bounds(parts).y1*_SCALE == pytest.approx(max(p[3] for p in own))


@pytest.mark.parametrize("gap,kept", [(0, 5), (12, 4)])
def test_粘连的上下标不当作首字母(gap, kept):
    ink = object.__new__(_Ink)
    ink.h, ink.base = 48., 52.
    # C、粘成一块的 ᵢμ、(、k、)；隔开一个词距时前面的字母属于上一个词。
    parts = [(12-gap, 27, 37-gap, 52, 234), (37, 26, 55, 59, 160), (57, 26, 64, 54, 94),
             (69, 27, 90, 53, 309), (95, 26, 103, 55, 95)]
    ink.parts = parts
    assert ink._complete("C(k)", parts) == parts[-kept:]
    assert ink._complete("β(k)", parts) == parts[-4:]  # β 本身就这么高


def test_粘连数字后的乘号不算数字(monkeypatch):
    ink = object.__new__(_Ink)
    ink.h, ink.base = 48., 55.
    cross = (171, 36, 196, 59, 182)
    monkeypatch.setattr(_Ink, "_cross", lambda self, p: [p] if p == cross else None)
    # χ = 1、粘成一块的 60、×
    ink.parts = parts = [(49, 34, 72, 60, 208), (77, 43, 104, 47, 80), (78, 50, 104, 53, 78),
                         (114, 32, 124, 58, 148), (129, 31, 165, 57, 443), cross]
    assert ink._complete("χ = 160", parts) == []


@pytest.mark.parametrize("word,skipped", [("By", True), ("They", True), ("Tvo", False), ("He", False), ("To", False)])
def test_英文短词不当作带下标的变量(word, skipped):
    assert bool(_SHORT_WORD.fullmatch(word)) is skipped


@pytest.mark.parametrize("before,base,script,after,text", [
    ("elastic moduli ", "C", "ii", " show only small changes", "elastic moduli Cii show only small changes"),
    ("the Fourier term ", "M", "Q", " of the wave is small", "the Fourier term MQ of the wave is small"),
    ("with energy ", "E", "f", " and momentum of the neutron", "with energy Ef and momentum of the neutron"),
    ("the strain wave ", "A", "2", " and the density wave", "the strain wave A2 and the density wave"),
])
def test_句中变量的下标按原图裁出(page, before, base, script, after, text):
    right = draw(page, [before+base, ("sub", script), after])
    block = read(page, text, right)
    assert block.source_text == before+"[MATH_001]"+after


@pytest.mark.parametrize("text", ["samples of Ni and Co are used in this work", "the state of He is stable in all fields",
                                  "in Fig; it is shown that Ti dissolves well"])
def test_没有下标的短词不裁(page, text):
    right = draw(page, [text])
    assert read(page, text, right).source_text == text


def test_line_missed_by_text_detection_is_read_again(page):
    lines, areas = column(page, ["coexistent, but the second phase disap-", "pears for large angles.",
                                 "Measurements of the magnetic torque"])
    reader = LineReader()
    found = recover_unread_lines(page, [lines[0], lines[2]], areas, reader)
    assert len(reader.calls) == 1 and abs(reader.calls[0].y0-lines[1]["box"][1]) < 4
    assert [line["text"] for line in found[2:]] == ["pears for large angles."]
    assert len(recover_unread_lines(page, [lines[0], lines[2]], areas, LineReader(.4))) == 2


def test_garbled_line_is_read_again_only_when_clearly_better(page):
    lines, areas = column(page, ["coexistent, but the second phase disap-", "pears for large angles.",
                                 "Measurements of the magnetic torque"])
    lines[1].update(text="p s f  l  a", confidence=.6)
    assert recover_unread_lines(page, lines, areas, LineReader(.99))[1]["text"] == "pears for large angles."
    assert recover_unread_lines(page, lines, areas, LineReader(.7))[1]["text"] == "p s f  l  a"
    lines[1]["confidence"] = .9
    reader = LineReader(.99)
    assert recover_unread_lines(page, lines, areas, reader) == lines and not reader.calls


def test_fully_read_page_and_figures_trigger_no_second_reading(page):
    lines, areas = column(page, ["coexistent, but the second phase", "pears for large angles."])
    serif(page, "axis label inside a figure", 50, 200)
    reader = LineReader()
    areas.append(dict(label="figure", confidence=.9, box=[40, 160, 330, 260]))
    assert recover_unread_lines(page, lines, areas, reader) == lines and not reader.calls


@pytest.mark.skipif(not (PDF.is_file() and DB.is_file()), reason="本机没有私有离线语料")
def test_real_scan_recovers_glyphs_across_pages():
    digest = hashlib.sha256(PDF.read_bytes()).hexdigest()
    expected = {7: 7, 13: 4, 17: 1, 21: 3, 27: 1, 30: 1, 33: 1, 38: 7, 44: 2,
                61: 2, 51: 3, 53: 1, 59: 1, 60: 1}
    db = sqlite3.connect(DB.as_uri()+"?mode=ro&immutable=1", uri=True)
    try:
        with fitz.open(PDF) as doc:
            for number, total in expected.items():
                row = db.execute("SELECT value FROM cache WHERE key LIKE ? ORDER BY key DESC",
                                 (f"strict-scan-input-v2:{digest}:{number-1}:%",)).fetchone()
                data = json.loads(row[0])
                ir = LocalOnnxPerception().extract_page(doc[number-1], data["lines"], data["areas"],
                                                        page_number=number-1)
                origins = [o for b in ir.blocks for o in b.evidence.get("math_sources", ())]
                assert origins.count("omitted_glyph") == total, number
                if number == 44:
                    caption, = [b for b in ir.blocks if b.kind == "caption"]
                    assert "Scale" not in caption.source_text and "B. [MATH" in caption.source_text
                    lattice, = [m for m in caption.inline_maths if "2.881" in m.raw_ocr]
                    assert lattice.box[1] > 403
    finally:
        db.close()
