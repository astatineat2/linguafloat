"""Batch 3. Exercise saved PDF objects and the real read-only scan input cache."""
from collections import Counter
from contextlib import closing
import hashlib
from itertools import combinations
import json
from pathlib import Path
import re
import sqlite3
import threading
from types import SimpleNamespace as NS

import numpy as np
import pymupdf as fitz
import pytest

from linguafloat import document_quantities
from linguafloat.document_core import Cancelled, JobControl
from linguafloat.document_graphics import graphic_font_resolver
from linguafloat.document_pdf import append_bilingual
from linguafloat.document_scan_ir import InlineMathCrop, ScanBlock, ScanPageIR, render_transparent_crop
from linguafloat.document_scan_layout import ScanAnalyzer
from linguafloat.document_scan_perception import LocalOnnxPerception
from linguafloat.document_scan_reflow import (
    render_scan_page_reflow, translate_and_render_scan_ir, translate_scan_ir,
    translate_scan_page_reflow, validate_math_placeholders,
)


def block(i, text, kind="paragraph", **kw):
    box = kw.pop("box", (33, 45, 152, 76))
    return ScanBlock(f"B{i}", 0, 0, i, kind, box, text, **kw)


def page_ir(page, *blocks):
    return ScanPageIR(page.number, page.rect.width, page.rect.height, blocks=list(blocks))


@pytest.fixture
def page():
    with fitz.open() as doc:
        page = doc.new_page(width=300, height=230)
        page.insert_text((45, 62), "Original text", fontsize=11)
        yield page


def crop(i, offset=3, height=12, width=16):
    with fitz.open() as doc:
        p = doc.new_page(width=width, height=height)
        p.draw_line((0, 0), (width, height), width=1)
        png, w, h = render_transparent_crop(p, tuple(p.rect), dpi=288, pad_pt=0)
        return InlineMathCrop(f"[MATH_{i:03d}]", tuple(p.rect), w, h, offset, png, "T_N")


def test_math_multisets_allow_reordering_and_four_digits():
    crops = [crop(1), crop(2), crop(1001)]
    source = "For [MATH_001] and [MATH_002] near [MATH_1001]"
    assert validate_math_placeholders(source, "[MATH_002]与[MATH_001]在[MATH_1001]附近", crops) == (True, "")
    assert not validate_math_placeholders(source, source, crops[:2])[0]
    assert not validate_math_placeholders(source, source, crops + [crop(3)])[0]
    assert not validate_math_placeholders("x", "译文[MATH_1]", [])[0]


@pytest.mark.parametrize("bad,detail", [
    ("测量值", "[MATH_001]"), ("[MATH_001][MATH_001]", "多出"),
    ("[MATH_001][MATH_002]", "[MATH_002]"), ("[MATH_1]", "[MATH_1]"),
    ("[MATH_001]［MATH_002］", "格式"), ("[MATH_001] MATH_001", "格式"),
])
def test_constrained_math_retry(page, bad, detail):
    b = block(1, "Measure [MATH_001]", inline_maths=[crop(1)])
    prompts = []

    def fragment(text, context, *, part, validate):
        assert text == b.source_text
        prompts.append(context)
        answer = bad if len(prompts) == 1 else "测量[MATH_001]"
        validate(answer)
        return answer

    result, failed = translate_scan_ir(page_ir(page, b), NS(translate_fragment=fragment))
    assert not failed and result.blocks[0].translated_text == "测量[MATH_001]"
    assert len(prompts) == 2 and "[MATH_NNN]" in prompts[0] and detail in prompts[1]


@pytest.mark.parametrize("corrected", [True, False])
def test_mask_before_assess_and_numeric_diff_even_on_shared_reply(page, monkeypatch, corrected):
    b = block(1, "At [MATH_001] the change is 4%.", inline_maths=[crop(1)])
    prompts, inputs = [], []
    assess, numbers = document_quantities.assess, document_quantities.numbers

    def checked(a, b):
        inputs.extend((a, b))
        return assess(a, b)

    def counted(value):
        inputs.append(value)
        return numbers(value)

    monkeypatch.setattr(document_quantities, "assess", checked)
    monkeypatch.setattr(document_quantities, "numbers", counted)

    def shared(text, context, **kwargs):
        prompts.append(context)  # Shared replies can skip the validate callback.
        return "变化为4%[MATH_001]" if corrected and len(prompts) > 1 else "变化为5%[MATH_001]"

    result, retained = translate_scan_ir(page_ir(page, b), NS(translate_fragment=shared))
    assert inputs and all("001" not in value for value in inputs)
    assert 2 <= len(prompts) <= 3
    assert "缺失 4%" in prompts[1] and "多出 5%" in prompts[1]
    if corrected:
        assert not retained and result.blocks[0].translated_text == "变化为4%[MATH_001]"
    else:
        assert result.blocks[0].translated_text == ""
        item, = retained
        assert item["block_id"] == "B1" and item["box"] == list(b.box)
        assert item["coordinates"] == "top-left" and item["status"] == "untranslated"
        assert "4%" in item["reason"]


def test_simple_translator_rejects_changed_units_and_stale_output(page):
    b = block(1, "Measured at 7 cm", translated_text="旧译文")
    result, retained = translate_scan_ir(page_ir(page, b), NS(translate=lambda text: "测量值为 7 mm"))
    assert not result.blocks[0].translated_text and "单位" in retained[0]["reason"]


def test_skip_roles_toc_caption_and_gate(page):
    skipped = [block(i, "protected", kind) for i, kind in enumerate(
        ("header_footer", "reference_block", "table", "display_equation", "figure"))]
    skipped += [block(5, "do not send", preserved=True)]
    numbers = [block(i, s) for i, s in enumerate(("…!?", "VIII", "529"), 6)]
    toc = block(9, "Introduction", "toc_entry", toc_page_num="197")
    cap = block(10, "TABLE VII. Values [MATH_001]", "caption", inline_maths=[crop(1)])
    calls, checkpoints = {}, []
    barrier = threading.Barrier(2)

    def fragment(text, context, **kw):
        calls[text] = context
        barrier.wait(timeout=4)
        return "引言" if text == "Introduction" else "表 VII. 数值[MATH_001]"

    translator = NS(translate_fragment=fragment, gate=NS(maximum=2),
                    control=NS(checkpoint=lambda: checkpoints.append(1)))
    result, failed = translate_scan_ir(page_ir(page, *skipped, *numbers, toc, cap), translator)
    assert not failed and set(calls) == {"Introduction", cap.source_text}
    assert len(checkpoints) >= 2 and all(b.preserved for b in result.blocks[6:9])
    assert "VII" in calls[cap.source_text] and "[MATH_NNN]" in calls[cap.source_text]
    assert result.blocks[-2].toc_page_num == "197" and "197" not in calls["Introduction"]


def test_cancellation_propagates(page):
    def cancel(*args):
        raise Cancelled("stop")

    with pytest.raises(Cancelled):
        translate_scan_ir(page_ir(page, block(1, "Body")), NS(translate=cancel))


def test_number_labels_and_punctuation_do_not_use_translator(page):
    items = [block(i, label) for i, label in enumerate(["(ix)", "Ⅳ", "123.", "—", "···", "1.25"])]
    result, failed = translate_scan_ir(page_ir(page, *items), NS(translate=lambda _: pytest.fail("sent label")))
    assert not failed and all(b.preserved for b in result.blocks)


def test_exhausted_marker_retries_do_not_leak_stale_text(page):
    b = block(1, "Observe [MATH_001]", translated_text="旧译文", inline_maths=[crop(1)])
    calls = []

    def invalid(text):
        calls.append(text)
        return "观察[MATH_002]"

    result, failed = translate_scan_ir(page_ir(page, b), NS(translate=invalid))
    assert 2 <= len(calls) <= 3 and result.blocks[0].translated_text == ""
    assert "[MATH_001]" in failed[0]["reason"] and "[MATH_002]" in failed[0]["reason"]


def test_caption_roman_number_is_not_disposable(page):
    cap = block(1, "TABLE VII. Observations", "caption")
    result, failed = translate_scan_ir(page_ir(page, cap), NS(translate=lambda _: "表 VIII. 观察结果"))
    assert failed and "VII" in failed[0]["reason"] and not result.blocks[0].translated_text


def test_mixed_failure_red_frame_and_copy(page):
    def translate(text):
        if text == "Missing":
            raise RuntimeError("offline")
        return "已翻译"

    ir = page_ir(page, block(1, "Missing"), block(2, "Good"))
    fragment, failed, placed, meta = translate_and_render_scan_ir(page, ir, NS(translate=translate))
    with fragment:
        assert len(failed) == 1 and "offline" in failed[0]["reason"]
        assert len(placed) == 2 and len(fragment[0].get_image_info()) == 1
        text = fragment[0].get_text()
        assert "未翻译 B1" in text and "已翻译" in text
        assert any(d["color"] == pytest.approx((198/255, 40/255, 40/255))
                   for d in fragment[0].get_drawings() if d["color"])


def test_failed_crop_without_intersection_keeps_text_and_label(page):
    b = block(1, "Unavailable source crop " * 25, box=(301, 40, 330, 60))
    doc, placed, meta = render_scan_page_reflow(page, page_ir(page, b))
    with doc:
        assert all("未翻译 B1" in p.get_text() for p in doc)
        assert sum(p.get_text().count("Unavailable") for p in doc) == 25
        check_geometry(doc, placed, page.rect)


def test_missing_glyphs_preserve_copy_and_normalize_scientific_runs(page):
    text = "科学 3d⁴4s² 𝛼 𠀀"
    doc, _, meta = render_scan_page_reflow(page, page_ir(page, block(1, text, translated_text=text)))
    with doc:
        assert "科学 3d^4 4s² 𝛼 𠀀" in doc[0].get_text()


@pytest.mark.skipif(not Path("C:/Windows/Fonts/simsun.ttc").exists(), reason="Windows fonts unavailable")
def test_selected_mixed_faces_and_builtin_glyph_recovery(page):
    resolver = graphic_font_resolver("simsun", "times")
    ir = page_ir(page, block(1, "Title", "title", translated_text="研究 chromium"),
                 block(2, "Body", translated_text="测量 𝛼"))
    doc, placed, meta = render_scan_page_reflow(page, ir, font_resolver=resolver)
    with doc:
        assert len(resolver.report()["used_faces"]) == 2
        assert "研究 chromium" in doc[0].get_text() and "测量 𝛼" in doc[0].get_text()
        assert {s["size"] for s in spans(doc[0])} == {13.5, 9.5}
        check_geometry(doc, placed, page.rect)


def spans(p):
    return [s for b in p.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)["blocks"]
            for line in b["lines"] for s in line["spans"]]


def check_geometry(doc, placed, rect):
    assert len(doc)
    for index, p in enumerate(doc):
        assert p.rect == rect
        bounds = p.rect + (-.05, -.05, .05, .05)
        for item in p.get_image_info() + spans(p):
            assert bounds.contains(fitz.Rect(item["bbox"])), item["bbox"]
        assert all(bounds.contains(d["rect"]) for d in p.get_drawings())
        boxes = [fitz.Rect(r["render_box"]) for r in placed if r["render_page_index"] == index]
        assert all(bounds.contains(b) and not b.is_empty for b in boxes)
        assert not any(a.intersects(b) for a, b in combinations(boxes, 2))


@pytest.mark.parametrize("kind,size", [("paragraph", 9.5), ("caption", 8.5)])
def test_tall_inline_images_use_signed_scaled_baseline_and_never_collide(page, kind, size):
    maths = [crop(i, offset, height, 21) for i, (offset, height) in
             enumerate([(9, 30), (-2, 11), (1, 16), (8, 17)] * 3, 1)]
    text = "\n".join("测量"+m.id+" antiferromagnetic 样品" for m in maths)
    ir = page_ir(page, block(1, text, kind, translated_text=text, inline_maths=maths))
    fragment, placed, meta = render_scan_page_reflow(page, ir)
    with fragment, fitz.open(stream=fragment.tobytes(), filetype="pdf") as saved:
        check_geometry(saved, placed, page.rect)
        images = []
        for p in saved:
            lines = [s for s in spans(p) if "测量" in s["text"]]
            boxes = [fitz.Rect(im["bbox"]) for im in p.get_image_info()]
            assert len(boxes) == len(lines)
            assert "MATH" not in p.get_text()
            for line, box in zip(lines, boxes):
                m = maths[len(images)]
                scale = min(1, max(size*1.9, 16)/m.height_pt)
                assert box.y1 == pytest.approx(line["origin"][1] + scale*m.baseline_offset_pt, abs=.02)
                assert box.height == pytest.approx(m.height_pt*scale, abs=.02)
                assert 28 <= box.x0 < box.x1 <= 272 and 33.99 <= box.y0 < box.y1 <= 200.01
                images.append(box)
            extents = [box | fitz.Rect(s["bbox"]) for box, s in zip(boxes, lines)]
            assert all(a.y1 <= b.y0 for a, b in zip(extents, extents[1:]))
        assert len(images) == len(maths)


def test_wrap_moves_whole_word_and_math_to_new_line(page):
    m = crop(1, 1, 12, 45)
    text = "测"*22 + "chromium" + "比"*17 + m.id
    frag, placed, _ = render_scan_page_reflow(page, page_ir(page, block(
        1, text, translated_text=text, inline_maths=[m])))
    with frag:
        assert any(s["text"].startswith("chromium") for s in spans(frag[0]))
        assert frag[0].get_image_info()[0]["bbox"][0] == pytest.approx(29, abs=.02)
        check_geometry(frag, placed, page.rect)


def test_continuation_repeats_header_and_stitches_both_sheets(page):
    text = "\n".join(f"行号{i}" for i in range(18))
    ir = page_ir(page, block(1, "Journal", "header_footer"), block(2, text, translated_text=text))
    fragment, placed, meta = render_scan_page_reflow(page, ir)
    with fragment, fitz.open() as dual:
        assert len(fragment) == 2
        check_geometry(fragment, placed, page.rect)
        assert all("Journal" in p.get_text() for p in fragment)
        assert "第 1 页（续 2）" in fragment[1].get_text()
        append_bilingual(dual, page.parent, 0, fragment, "side_by_side")
        with fitz.open(stream=dual.tobytes(), filetype="pdf") as saved:
            assert len(saved) == 2
            for i, p in enumerate(saved, 1):
                assert f"Original 1 | Translation {i}/2" in p.get_text()
                assert "Original text" in p.get_text()
            assert "行号17" in saved[1].get_text()


def test_multilevel_toc_hanging_wrap_right_alignment(page):
    items = [block(i, "Title", "toc_entry", toc_indent_level=level, toc_page_num=str(900+i),
                   translated_text="主题" + ("长标题"*13 if i == 2 else ""))
             for i, level in enumerate([0, 1, 2, 5])]
    fragment, placed, _ = render_scan_page_reflow(page, page_ir(page, *items))
    with fragment:
        check_geometry(fragment, placed, page.rect)
        runs = spans(fragment[0])
        assert [s["origin"][0] for s in runs if "主题" in s["text"]] == pytest.approx([28, 42, 56, 84])
        assert any(s["origin"][0] > 56 for s in runs if "标题" in s["text"] and "主题" not in s["text"])
        assert "·" in fragment[0].get_text()
        for b in items:
            number, = fragment[0].search_for(b.toc_page_num)
            assert number.x1 == pytest.approx(272, abs=.1)


def test_toc_wide_formula_respects_hanging_indent_and_number(page):
    m = crop(1, 2, 10, 150)
    text = "标题 [MATH_001]"
    item = block(1, text, "toc_entry", translated_text=text, inline_maths=[m], toc_page_num="189")
    doc, placed, _ = render_scan_page_reflow(page, page_ir(page, item), columns=2)
    with doc:
        im, = doc[0].get_image_info()
        number, = doc[0].search_for("189")
        assert im["bbox"][2] <= number.x0 - 6
        assert "·" in doc[0].get_text()
        check_geometry(doc, placed, page.rect)


def test_two_columns_opaque_plates_and_reference(page):
    items = [block(i, "", kind, box=(30, 30, 150, 190))
             for i, kind in enumerate(("figure", "table", "display_equation"))]
    items.append(block(3, "Fawcett 1988", "reference_block"))
    fragment, placed, _ = render_scan_page_reflow(page, page_ir(page, *items), columns=2)
    with fragment:
        check_geometry(fragment, placed, page.rect)
        assert len(fragment) == 2
        assert len(fragment[0].get_image_info()) == 2
        for i, info in enumerate(fragment[0].get_image_info()):
            r = fitz.Rect(info["bbox"])
            assert (r.x0 + r.x1)/2 == pytest.approx(84.5 + 131*i)
            assert r.height <= 166*.78+.01 and r.width/r.height == pytest.approx(.75, abs=.002)
        assert sum(d["width"] == pytest.approx(.3) for d in fragment[0].get_drawings()) == 2
        assert "Fawcett 1988" in fragment[1].get_text() or len(fragment[1].get_image_info()) == 2


def test_heading_keeps_next_and_footnotes_share_divider(page):
    items = [block(i, s, kind, translated_text=s) for i, (s, kind) in enumerate([
        ("\n".join(["正文"]*9), "paragraph"), ("标题", "heading"), ("新段落", "paragraph"),
        ("注释甲", "footnote"), ("注释乙", "footnote")])]
    fragment, placed, _ = render_scan_page_reflow(page, page_ir(page, *items))
    with fragment:
        assert "标题" not in fragment[0].get_text()
        assert "标题" in fragment[1].get_text() and "新段落" in fragment[1].get_text()
        rules = [d for d in fragment[1].get_drawings() if d["rect"].y0 > 30 and d["rect"].height == 0]
        assert len(rules) == 1
        check_geometry(fragment, placed, page.rect)


def test_fresh_ocr_cache_replay_and_reference_fence(page):
    cache, calls, translated = {}, [], []
    store = NS(get=lambda key: cache.get(key, "stale invalid data"), put=cache.__setitem__)
    translator = NS(store=store, control=JobControl(),
                    translate=lambda t: translated.append(t) or "正文")
    analyzer = ScanAnalyzer(translator, lambda event: None)
    original_builder = analyzer.build

    def recognize(p, positioned):
        calls.append(("OCR", positioned))
        return [dict(text="Main text.", box=[36, 55, 126, 65], horizontal=True),
                dict(text="Smith et al.", box=[38, 145, 156, 155], horizontal=True)]

    def predict(rgb, imgsz):
        calls.append(("layout", imgsz))
        return [NS(boxes=[])]

    analyzer.ocr.recognize = recognize
    analyzer.model = NS(predict=predict)
    for _ in range(2):
        doc, failed, placed, meta = translate_scan_page_reflow(
            page.parent, 0, "scan_ocr", analyzer, "digest", translator, None,
            reference_boxes=[(30, 140, 200, 170)], columns=2)
        with doc:
            assert not failed and meta["columns"] == 2
            assert "正文" in doc[0].get_text() and "Smith et al." in doc[0].get_text()
    assert calls == [("OCR", True), ("layout", 1024)] and len(cache) == 1
    assert translated == ["Main text."]*2 and analyzer.build == original_builder


def test_cached_page_entry_with_simple_translator_and_no_control(page):
    raw = json.dumps(dict(lines=[dict(text="A sentence.", box=[35, 50, 150, 60])], areas=[]))
    translator = NS(store=NS(get=lambda key: raw), translate=lambda s: "一个句子。")
    analyzer = ScanAnalyzer(translator, None)
    doc, failed, placed, meta = translate_scan_page_reflow(
        page.parent, 0, "scan_ocr", analyzer, "digest", translator, None)
    with doc:
        assert not failed and "一个句子。" in doc[0].get_text()
    assert not hasattr(translator, "control") and analyzer.emit is None


def test_empty_scan_preserves_page_and_reports_failure(page):
    translator = NS(store=NS(get=lambda key: '{"lines":[],"areas":[]}'), control=JobControl())
    analyzer = ScanAnalyzer(translator, lambda event: None)
    doc, failed, placed, meta = translate_scan_page_reflow(
        page.parent, 0, "scan_ocr", analyzer, "digest", translator, None)
    with doc:
        assert failed[0]["status"] == "untranslated" and not placed
        assert doc[0].get_text() == page.get_text()


PDF = Path("D:/翻译测试资料/bug/Spin-density-wave antiferromagnetism in chromium(2).pdf")
DB = Path("D:/翻译测试资料/bug_v0355_full/Spin-density-wave_Cr/store.sqlite3")


def alpha_hash(pix):
    return hashlib.sha256(pix.samples).digest()


@pytest.mark.skipif(not (PDF.is_file() and DB.is_file()), reason="private offline fixture unavailable")
@pytest.mark.parametrize("number", [0, 1, 10, 33, 38], ids=["P1", "P2", "P11", "P34", "P39"])
def test_real_cached_scan_and_stitch(number):
    # v0.35.5 stores no Batch 3 marker-aware replies. Use a deterministic language
    # stand-in, keeping the real scientific values, lengths and marker positions.
    def offline(text):
        return re.sub(r"\b(the|and|with|from|above|below)\b",
                      lambda m: {"the": "该", "and": "和", "with": "具有", "from": "从",
                                 "above": "高于", "below": "低于"}[m[0]], text)

    class Capture(LocalOnnxPerception):
        def extract_page(self, *args, **kwargs):
            self.ir = super().extract_page(*args, **kwargs)
            return self.ir

    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro&immutable=1", uri=True)) as db, fitz.open(PDF) as doc:
        digest = hashlib.sha256(PDF.read_bytes()).hexdigest()
        hits = []

        def cached(key):
            assert key.startswith(f"strict-scan-input-v2:{digest}:{number}:")
            row = db.execute("SELECT value FROM cache WHERE key=?", (key,)).fetchone()
            assert row, key
            hits.append(key)
            return row[0]

        translator = NS(store=NS(get=cached), control=JobControl(), translate=offline, job=NS(target="zh"))
        analyzer = ScanAnalyzer(translator, lambda event: None)
        backend = Capture()
        fragment, failed, placed, meta = translate_scan_page_reflow(
            doc, number, "scan_ocr", analyzer, digest, translator, lambda event: None, perception=backend)
        with fragment, fitz.open(stream=fragment.tobytes(), filetype="pdf") as saved, fitz.open() as dual:
            assert len(hits) == 1 and not failed
            assert {b.id for b in backend.ir.blocks} == {p["block_id"] for p in placed}
            check_geometry(saved, placed, doc[number].rect)
            expected, embedded = Counter(), Counter()
            for b in backend.ir.blocks:
                for m in b.inline_maths:
                    expected[alpha_hash(fitz.Pixmap(None, fitz.Pixmap(m.png_bytes)))] += 1
            assert expected
            for p in saved:
                assert "MATH_" not in p.get_text() and "未翻译" not in p.get_text()
                # get_image_info(xrefs=True) keys by RGB digest alone. All-black
                # formulae of equal dimensions differ only in their soft masks.
                masks = {im[7].encode(): im[1] for im in p.get_images() if im[1]}
                for name in re.findall(rb"/(\w+)\s+Do\b", p.read_contents()):
                    if name in masks:
                        embedded[alpha_hash(fitz.Pixmap(saved, masks[name]))] += 1
            assert embedded == expected
            append_bilingual(dual, doc, number, saved, "side_by_side")
            with fitz.open(stream=dual.tobytes(), filetype="pdf") as stitched:
                assert len(stitched) == len(saved)
                for i, sheet in enumerate(stitched):
                    assert sheet.rect.width == doc[number].rect.width*2+20
                    assert f"Original {number+1} | Translation {i+1}/{len(saved)}" in sheet.get_text()
                    panel = fitz.Rect(doc[number].rect.width+20, 26, sheet.rect.width, sheet.rect.height)
                    assert sheet.get_text(clip=panel).split() == saved[i].get_text().split()
                    # A translated PDF form can round glyph antialiasing differently.
                    before = np.frombuffer(saved[i].get_pixmap().samples, dtype=np.uint8).astype(int)
                    after = np.frombuffer(sheet.get_pixmap(clip=panel).samples, dtype=np.uint8)
                    assert np.abs(before-after).sum() < .001*(255-before).sum()
