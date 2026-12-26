"""Check both placement records and the actual saved multi-column PDF objects."""
from collections import Counter
from contextlib import closing
import hashlib
from itertools import combinations
import re
import sqlite3
from types import SimpleNamespace as NS

import pymupdf as fitz
import pytest

from linguafloat.document_core import JobControl
from linguafloat.document_pdf import append_bilingual
from linguafloat.document_scan_ir import ScanBlock, ScanPageIR
from linguafloat.document_scan_layout import ScanAnalyzer
from linguafloat.document_scan_perception import LocalOnnxPerception
from linguafloat.document_scan_sentences import join_within_page
from linguafloat.document_scan_reflow import (
    render_scan_page_reflow, translate_and_render_scan_ir, translate_scan_page_reflow,
)
from test_v0360_batch3_reflow import DB, PDF, alpha_hash, crop, spans


def block(index, column, text="正文", kind="paragraph", box=(30, 40, 145, 70), **attrs):
    return ScanBlock(str(index), 0, column, index, kind, box, text, translated_text=text, **attrs)


def layout(page, blocks, count=2):
    width, height = page.rect.width, page.rect.height
    columns = [(index*width/count, 0, (index+1)*width/count, height) for index in range(count)]
    return ScanPageIR(0, width, height, columns, blocks)


@pytest.fixture
def page():
    with fitz.open() as source:
        original = source.new_page(width=400, height=430)
        original.insert_text((38, 60), "Original panel")
        yield original


def check_geometry(doc, placed, ir):
    margin = max(24, ir.width*.045)
    body = fitz.Rect(margin, 34, ir.width-margin, ir.height-30) + (-.05, -.05, .05, .05)
    strip = fitz.Rect(margin, 0, ir.width-margin, 27) + (-.05, -.05, .05, .05)
    assert {item["block_id"] for item in placed} == {item.id for item in ir.blocks}
    assert {item["render_page_index"] for item in placed} == set(range(len(doc)))
    for index, sheet in enumerate(doc):
        boxes = []
        for item in placed:
            if item["render_page_index"] == index:
                box = fitz.Rect(item["render_box"])
                assert not box.is_empty and (strip if item["kind"] == "header_footer" else body).contains(box), item
                boxes.append(box)
        for first, second in combinations(boxes, 2):
            assert not first.intersects(second), (index, first, second)
        for draw in spans(sheet) + sheet.get_image_info() + sheet.get_drawings():
            rect = fitz.Rect(draw.get("bbox", draw.get("rect")))
            assert body.contains(rect) or strip.contains(rect), (index, rect, draw.get("text"))


@pytest.mark.parametrize("width,count,column,override,expected", [
    (400, 1, 0, None, 1), (400, 2, 0, None, 2), (400, 2, 1, None, 2),
    (400, 2, -1, None, 1), (400, 2, 0, 1, 1), (400, 1, 0, 2, 2),
    (303, 2, 0, None, 1), (304, 2, 0, None, 2),
])
def test_column_selection(width, count, column, override, expected):
    with fitz.open() as source:
        page = source.new_page(width=width, height=420)
        ir = layout(page, [block(0, 0, "Journal", "header_footer"), block(1, column)], count)
        fragment, placed, meta = render_scan_page_reflow(page, ir, columns=override)
        with fragment:
            assert meta["columns"] == expected
            assert placed[-1]["size"] == (8.6 if expected == 2 else 9.5)
            if column == 1 and expected == 2:
                assert placed[-1]["render_box"][0] > width/2


@pytest.mark.parametrize("plate_column,kind", [(-1, "table"), (0, "table"), (1, "figure"), (0, "display_equation")])
def test_spanning_bands_separate_mapped_columns(page, plate_column, kind):
    ir = layout(page, [block(0, -1, "标题", "title"), block(1, 0, "左段\n左段"), block(2, 1, "右段"),
                       block(3, plate_column, "", kind, (24, 38, 376, 88)),
                       block(4, 0, "左栏"), block(5, 1, "右栏\n右栏")])
    fragment, placed, meta = render_scan_page_reflow(page, ir)
    with fragment:
        assert len(fragment) == 1
        assert meta["bands"] == ["spanning", "two_col", "spanning", "two_col"]
        check_geometry(fragment, placed, ir)
        title, left, right, plate, lower_left, lower_right = [fitz.Rect(item["render_box"]) for item in placed]
        assert title.x0 == plate.x0 == 24 and title.x1 == plate.x1 == 376
        assert title.y1 <= left.y0 == right.y0 and max(left.y1, right.y1) <= plate.y0
        assert plate.y1 <= lower_left.y0 == lower_right.y0
        assert left.x1 == lower_left.x1 == 192 and right.x0 == lower_right.x0 == 208


@pytest.mark.parametrize("left_lines,right_lines", [(39, 37), (39, 5), (4, 39)])
def test_columns_share_continuations_and_resume_spanning(page, left_lines, right_lines):
    ir = layout(page, [block(0, -1, "Journal", "header_footer"), block(1, -1, "标题", "title"),
                       block(2, 0, "左段\n"*left_lines), block(3, 1, "右段\n"*right_lines),
                       block(4, -1, "末段")])
    fragment, placed, meta = render_scan_page_reflow(page, ir)
    with fragment, fitz.open() as dual:
        assert len(fragment) == meta["page_count"] == 2
        check_geometry(fragment, placed, ir)
        for name, count, start in [("2", left_lines, 24), ("3", right_lines, 208)]:
            segments = [item for item in placed if item["block_id"] == name]
            assert [item["render_page_index"] for item in segments] == ([0, 1] if count > 30 else [0])
            assert all(item["render_box"][0] == start for item in segments)
        assert placed[-1]["render_page_index"] == 1 and placed[-1]["render_box"][0] == 24
        append_bilingual(dual, page.parent, 0, fragment, "side_by_side")
        with fitz.open(stream=dual.tobytes(), filetype="pdf") as saved:
            assert len(saved) == 2
            for index, sheet in enumerate(saved):
                assert "Original panel" in sheet.get_text() and sheet.get_text().count("Journal") == 1
                assert sheet.get_text(clip=(420, 26, 820, 456)).split() == fragment[index].get_text().split()
            copied = "".join(sheet.get_text() for sheet in saved)
            assert copied.count("左段") == left_lines and copied.count("右段") == right_lines
            assert copied.count("末段") == 1


def test_continuous_toc_wraps_below_title_and_aligns_numbers(page):
    entries = [block(index, int(index >= 12), "主题", "toc_entry", toc_page_num=str(400+index),
                     toc_indent_level=index % 5) for index in range(50)]
    ir = layout(page, [block(51, -1, "目录", "title"), *entries])
    fragment, placed, meta = render_scan_page_reflow(page, ir)
    with fragment:
        assert len(fragment) == 1
        check_geometry(fragment, placed, ir)
        rows = [fitz.Rect(item["render_box"]) for item in placed[1:]]
        assert rows[12].x0 == 24 and rows[-1].x0 == 208
        assert rows[0].y0 == next(row.y0 for row in rows if row.x0 == 208)
        for entry, row in zip(entries, rows, strict=True):
            number, = fragment[0].search_for(entry.toc_page_num)
            assert number.x1 == pytest.approx(row.x1, abs=.1)
        assert [rect.x0 for rect in fragment[0].search_for("主题")[:5]] == pytest.approx([24, 34, 44, 54, 54])


def test_single_stream_uses_deeper_left_cursor_before_spanning(page):
    ir = layout(page, [block(0, -1, "摘要"), block(1, 0, "内容\n"*35), block(2, -1, "结束")])
    fragment, placed, _ = render_scan_page_reflow(page, ir)
    with fragment:
        check_geometry(fragment, placed, ir)
        intro, left, right, end = placed
        assert left["render_box"][1] == right["render_box"][1] > intro["render_box"][3]
        assert left["render_box"][2] < right["render_box"][0]
        assert end["render_page_index"] == 1 and end["render_box"][1] == 34


def test_tall_plate_skips_both_short_columns_without_clipping(page):
    ir = layout(page, [block(0, -1, "摘要\n"*15), block(1, 0, "", "figure", (40, 20, 140, 410)),
                       block(2, 0, "图注", "caption"), block(3, 0, "", "display_equation", (40, 20, 80, 40))])
    fragment, placed, _ = render_scan_page_reflow(page, ir)
    with fragment:
        check_geometry(fragment, placed, ir)
        assert len(fragment) == 2 and placed[1]["render_page_index"] == 1
        assert fitz.Rect(placed[1]["render_box"]).height == pytest.approx((430-64)*.85)
        assert fitz.Rect(placed[3]["render_box"]).width == pytest.approx(40*1.05)
        assert placed[2]["size"] == 7.8


def test_mixed_failure_preserves_other_column_but_not_stale_translation(page):
    def translate(text):
        if text == "Missing":
            raise RuntimeError("offline")
        return "温度为 12 K"

    ir = layout(page, [block(0, 0, "Missing"), block(1, 1, "Temperature 12 K")])
    ir.blocks[0].translated_text = "过期译文"
    fragment, failed, placed, meta = translate_and_render_scan_ir(page, ir, NS(translate=translate))
    with fragment:
        assert meta["columns"] == 2 and [item["block_id"] for item in failed] == ["0"]
        check_geometry(fragment, placed, ir)
        assert "过期译文" not in fragment[0].get_text()
        assert "未翻译 0" in fragment[0].get_text(clip=(24, 34, 192, 400))
        assert "温度为 12 K" in fragment[0].get_text(clip=(208, 34, 376, 400))
        assert len(fragment[0].get_image_info()) == 1


def check_maths(doc, ir):
    expected = Counter(alpha_hash(fitz.Pixmap(None, fitz.Pixmap(math.png_bytes)))
                       for item in ir.blocks for math in item.inline_maths)
    embedded = Counter()
    for sheet in doc:
        assert "MATH_" not in sheet.get_text()
        masks = {image[7].encode(): image[1] for image in sheet.get_images() if image[1]}
        for name in re.findall(rb"/(\w+)\s+Do\b", sheet.read_contents()):
            if name in masks:
                embedded[alpha_hash(fitz.Pixmap(doc, masks[name]))] += 1
    assert expected and embedded == expected


def test_math_wraps_at_both_gutters_and_spanning_baseline(page):
    math = crop(1, offset=3, height=22, width=240)
    ir = layout(page, [block(index, column, "测量"*6 + math.id + "\n下一行", inline_maths=[math])
                       for index, column in enumerate([-1, 0, 1])])
    fragment, placed, _ = render_scan_page_reflow(page, ir)
    with fragment, fitz.open(stream=fragment.tobytes(), filetype="pdf") as saved:
        check_geometry(saved, placed, ir)
        check_maths(saved, ir)
        images = [fitz.Rect(image["bbox"]) for image in saved[0].get_image_info()]
        for image, item in zip(images, placed, strict=True):
            assert (fitz.Rect(item["render_box"]) + (-.01, -.01, .01, .01)).contains(image)
        baseline = next(span["origin"][1] for span in spans(saved[0]) if "测量" in span["text"])
        assert images[0].y1 == pytest.approx(baseline + 3*images[0].height/math.height_pt, abs=.01)
        for image in images[1:]:
            assert not any(image.intersects(fitz.Rect(span["bbox"])) for span in spans(saved[0]))
        assert images[1].x0 == pytest.approx(25) and images[2].x0 == pytest.approx(209)


def mock_chinese(text):
    """Model Chinese length by English word length, retaining quantities, acronyms and crop IDs."""
    def substitute(match):
        word = match[0]
        if word.isupper():
            return word
        return ("磁性研究结果" * len(word))[:(len(word)+2)//3]

    translated = re.sub(r"\b[A-Za-z]{2,}\b", substitute, text, flags=re.ASCII)
    return re.sub(r"(?<=[一-鿿]) +(?=[一-鿿])", "", translated)


class Capture(LocalOnnxPerception):
    def extract_page(self, *args, **kwargs):
        self.ir = super().extract_page(*args, **kwargs)
        return self.ir


@pytest.mark.skipif(not (PDF.is_file() and DB.is_file()), reason="private offline fixture unavailable")
def test_cached_chromium_page_parity():
    lengths = {}
    digest = hashlib.sha256(PDF.read_bytes()).hexdigest()
    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro&immutable=1", uri=True)) as database, fitz.open(PDF) as source:
        for number in (1, 2, 11, 14, 34, 39, 61):
            hits = []

            def cached(key):
                assert key.startswith(f"strict-scan-input-v2:{digest}:{number-1}:")
                row = database.execute("SELECT value FROM cache WHERE key=?", (key,)).fetchone()
                assert row, key
                hits.append(key)
                return row[0]

            translator = NS(store=NS(get=cached), control=JobControl(), translate=mock_chinese)
            backend = Capture()
            fragment, failed, placed, meta = translate_scan_page_reflow(
                source, number-1, "scan_ocr", ScanAnalyzer(translator, lambda event: None), digest,
                translator, None, perception=backend)
            with fragment, fitz.open(stream=fragment.tobytes(), filetype="pdf") as saved:
                assert len(hits) == 1 and not failed, (number, failed)
                assert meta["columns"] == 2
                # 被切成几块的同一标题会先并回；按并回后的块核对，并确认文字一个不少。
                # 跨栏断开的句子会整句移到前一块，公式随之重新编号，所以比较字符总数而不是顺序。
                whole = lambda ir: Counter(re.sub(r"\W+", "", re.sub(
                    r"MATH_\d+", "∑", "".join(item.source_text for item in ir.blocks)).replace("∑", "公式")))
                merged = join_within_page(backend.ir)
                assert whole(merged) == whole(backend.ir)
                backend.ir = merged
                check_geometry(saved, placed, backend.ir)
                check_maths(saved, backend.ir)
                midpoint = backend.ir.width/2
                originals = {item.id: item for item in backend.ir.blocks}
                for item in placed:
                    original = originals[item["block_id"]]
                    if original.kind not in ("figure", "table", "display_equation"):
                        continue
                    box = fitz.Rect(item["render_box"])
                    if original.column_index == -1 or fitz.Rect(original.box).width > backend.ir.width*.56:
                        assert (box.x0 + box.x1)/2 == pytest.approx(midpoint)
                    elif original.column_index == 0:
                        assert box.x1 <= midpoint-8
                    else:
                        assert box.x0 >= midpoint+8
                if number == 1:
                    rows = [item for item in placed if item["kind"] == "toc_entry"]
                    assert len(rows) == 55 and len(saved) == 1
                    assert {item["render_box"][0] > midpoint for item in rows} == {False, True}
                assert "磁" in "".join(sheet.get_text() for sheet in saved)
                lengths[number] = len(saved)
                print(f"P{number}: {len(saved)} page(s), {len(saved)-1} continuation(s)")
    assert sum(length == 1 for length in lengths.values()) >= 5, lengths
