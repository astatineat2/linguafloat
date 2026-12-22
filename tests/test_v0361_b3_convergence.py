"""Scan validation contracts and rotated plate geometry, without a network provider."""
import ast
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pymupdf as fitz
import pytest

from linguafloat import document_quantities, document_scan_consensus as consensus
from linguafloat import document_scan_layout as layout, document_scan_perception as perception
from linguafloat import document_scan_reflow as reflow
from linguafloat import document_scan_validation as validation
from linguafloat.document_core import DocumentError
from linguafloat.document_scan_ir import ScanBlock, ScanPageIR, render_opaque_crop
from test_v0360_batch3_reflow import DB, PDF
from test_v0361_b1_multicolumn import mock_chinese


def test_reflow_has_no_layout_imports():
    tree = ast.parse(Path(reflow.__file__).read_text(encoding="utf8"))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [alias.name for alias in node.names]
            if isinstance(node, ast.ImportFrom) and node.module:
                names.append(node.module)
            assert not any("document_scan_layout" in name.split(".") for name in names)


def test_validation_exports_and_glyph_policy():
    assert layout._normalize_scan_glyphs is validation.normalize_scan_glyphs
    assert layout._describe_numeric_mismatch is validation.describe_numeric_mismatch
    assert layout.validate_scan_values is validation.validate_scan_values
    for name in ("canonical", "linkage_signature", "validate_inline_notation", "validate_block"):
        assert getattr(consensus, name) is getattr(validation, name)
    assert validation.normalize_scan_glyphs("3d⁴4s²") == "3d^4 4s²"
    assert layout._normalize_scan_glyphs("3d⁴4s²", SimpleNamespace(has_glyph=lambda code: True)) == "3d⁴4s²"
    assert validation.validate_scan_values("at 4%", "在 4% 时") == ""
    assert "缺失 4%" in validation.describe_numeric_mismatch("at 4%", "在 5% 时")
    with pytest.raises(DocumentError, match="数值校验失败"):
        validation.validate_scan_values("4%", "5%")


def test_notation_and_scientific_signatures():
    source = "The α-1,4 linkage of D-glucose"
    assert validation.linkage_signature(source) == validation.linkage_signature("D-葡萄糖的 α‐1，4 键")
    validation.validate_inline_notation(source, "D-葡萄糖的 α-1,4 键")
    with pytest.raises(DocumentError, match="连接位点"):
        validation.validate_inline_notation(source, "L-葡萄糖的 β-1,4 键")
    with pytest.raises(DocumentError, match="原文返回"):
        validation.validate_inline_notation(source, source)
    validation.validate_block("The XRD peak at 4℃", "4°C 的 XRD 峰")
    with pytest.raises(DocumentError, match="科学标识"):
        validation.validate_block("The XRD peak at 4℃", "4°C 的 XPS 峰")


def test_structured_placeholder_errors_and_legacy_text():
    source = "Measure [MATH_001]"
    crops = [SimpleNamespace(id="[MATH_001]")]
    assert validation.validate_math_placeholders(source, source, crops) == (True, {})
    assert reflow.validate_math_placeholders(source, source, crops) == (True, "")
    bad = "测量 [MATH_1]"
    valid, errors = validation.validate_math_placeholders(source, bad, crops)
    assert not valid and errors == {"译文缺失": ["[MATH_001]"], "译文占位符格式错误": ["[MATH_1]"]}
    assert reflow.validate_math_placeholders(source, bad, crops) == (
        False, "译文缺失 [MATH_001]；译文占位符格式错误 [MATH_1]")


def test_translation_rejections_and_review(monkeypatch):
    block = ScanBlock("x", 0, 0, 0, "caption", (0, 0, 40, 10), "TABLE IX. [MATH_001] at 4%",
                      inline_maths=[SimpleNamespace(id="[MATH_001]")])
    for target, detail in [(" ", "译文为空"), ("表 IX. 4%", "公式占位符校验失败"),
                           ("表 IX. [MATH_001] 5%", "缺失 4%"), ("表 X. [MATH_001] 4%", "请保留图表编号 IX")]:
        valid, reason = validation.validate_scan_translation(block, target)
        assert not valid and detail in reason
        with pytest.raises(DocumentError) as raised:
            reflow._validate(block, target)
        assert str(raised.value) == reason

    def assess(source, target):
        assert "001" not in source + target
        return "", "待核验"

    monkeypatch.setattr(document_quantities, "assess", assess)
    target = "表 IX. [MATH_001] 4%"
    assert validation.validate_scan_translation(block, target) == (True, "待核验")
    assert reflow._validate(block, target) == "待核验"


def test_quantity_check_keeps_scientific_exponents_and_normalizes_compatible_glyphs(monkeypatch):
    block = ScanBlock("x", 0, 0, 0, "paragraph", (0, 0, 40, 10), "2 × 10⁻⁵")
    assert validation.validate_scan_translation(block, "2e-5") == (True, "")
    assert not validation.validate_scan_translation(block, "2e-4")[0]

    def assess(source, target):
        assert source == target == "2 × 10⁻⁵ μm"
        return "", "checked"

    monkeypatch.setattr(document_quantities, "assess", assess)
    block.source_text = "2 × 10⁻⁵ µm"
    assert validation.validate_scan_translation(block, "2 × 10⁻⁵ μm") == (True, "checked")


@pytest.fixture
def page():
    with fitz.open() as document:
        yield document.new_page(width=600, height=800)


COLUMNS = [(0, 0, 300, 800), (300, 0, 600, 800)]


def vertical(order, box, column=0):
    return ScanBlock(f"P8-B{order+1:02d}", 7, column, order, "footnote", box, f"cell{order}",
                     preserved=True, evidence={"preservation_reason": "non_horizontal", "ocr_boxes": [list(box)]})


def test_rotated_cluster_saved_as_one_plate_beside_copyable_prose(page):
    cells = [vertical(index, (100, 70 + index*32, 112, 98 + index*32)) for index in range(20)]
    for cell in cells:
        page.draw_rect(cell.box, color=(0, 0, 1))
    prose = ScanBlock("P8-B21", 7, 1, 20, "paragraph", (320, 70, 530, 90), "Control", "右栏对照")
    blocks = perception._coalesce_non_horizontal_blocks(page, cells + [prose], COLUMNS)
    plate, right = blocks
    assert [(block.id, block.reading_order) for block in blocks] == [("P8-B01", 0), ("P8-B02", 1)]
    assert right.translated_text == prose.translated_text and right.column_index == 1
    assert plate.kind == "table_plate" and plate.preserved and plate.column_index == 0
    assert plate.evidence["coalesced_count"] == 20 and plate.evidence["crop_source"] == "native_crop"
    assert plate.evidence["preservation_reason"] == "non_horizontal"
    assert plate.evidence["ocr_boxes"] == [list(cell.box) for cell in cells]
    assert plate.source_text.split() == [cell.source_text for cell in cells]
    assert plate.box == (100, 70, 112, 706)
    assert plate.crop_png == render_opaque_crop(page, plate.box, pad_pt=0)
    ir = ScanPageIR(7, 600, 800, COLUMNS, blocks)
    assert ScanPageIR.from_dict(ir.to_dict()) == ir
    fragment, placed, meta = reflow.render_scan_page_reflow(page, ir)
    with fragment, fitz.open(stream=fragment.tobytes(), filetype="pdf") as saved:
        assert len(saved) == meta["page_count"] == 1 and meta["columns"] == 2
        assert len(saved[0].get_image_info()) == 1 and "右栏对照" in saved[0].get_text()
        assert placed[0]["render_box"][2] < 300 < placed[1]["render_box"][0]


@pytest.mark.parametrize("kind", ["paragraph", "heading", "caption"])
def test_union_must_not_cover_horizontal_text(page, kind):
    prose = ScanBlock("P8-B02", 7, 0, 1, kind, (70, 106, 185, 115), "Keep this line")
    blocks = [vertical(0, (100, 70, 112, 105)), prose, vertical(2, (100, 116, 112, 160))]
    assert perception._coalesce_non_horizontal_blocks(page, blocks, COLUMNS) == blocks


def test_singletons_distant_notes_and_different_columns_stay_intact(page):
    note = vertical(0, (285, 70, 299, 130))
    assert perception._coalesce_non_horizontal_blocks(page, [note], COLUMNS) == [note]
    blocks = [note, vertical(1, (285, 300, 299, 360)), vertical(2, (301, 70, 315, 130), 1)]
    assert perception._coalesce_non_horizontal_blocks(page, blocks, COLUMNS) == blocks
    fragment, placed, _ = reflow.render_scan_page_reflow(page, ScanPageIR(7, 600, 800, COLUMNS, [note]))
    with fragment:
        assert len(placed) == len(fragment[0].get_image_info()) == 1


def test_perception_recovers_short_cells_only_in_rotated_table_context(page):
    lines = [dict(text="Vertical label", box=(100, 80, 112, 420), horizontal=False),
             dict(text="0.35", box=(118, 105, 132, 123), horizontal=True),
             dict(text="B", box=(118, 122, 129, 134), horizontal=True),
             dict(text="A", box=(135, 165, 144, 174), horizontal=True),
             dict(text="Vertical notes", box=(148, 85, 161, 425), horizontal=False),
             dict(text="Ordinary footnote", box=(100, 455, 245, 468), horizontal=True)]
    areas = [dict(label="table_footnote", box=(95, 75, 165, 470))]
    backend = perception.LocalOnnxPerception()
    plate, note = backend.extract_page(page, lines, areas).blocks
    assert plate.kind == "table_plate" and plate.evidence["coalesced_count"] == 4
    assert "0.35" in plate.source_text and "B" in plate.source_text and not note.preserved
    assert plate.evidence["ocr_line_count"] == 5
    controls = backend.extract_page(page, lines[1:4], areas).blocks
    assert all(not block.preserved for block in controls)


@pytest.mark.skipif(not (PDF.is_file() and DB.is_file()), reason="private offline fixture unavailable")
def test_cached_rotated_table_and_neighbouring_figure_fit_one_sheet():
    digest = hashlib.sha256(PDF.read_bytes()).hexdigest()
    with closing(sqlite3.connect(DB.as_uri() + "?mode=ro&immutable=1", uri=True)) as database, fitz.open(PDF) as source:
        row = database.execute("SELECT value FROM cache WHERE key LIKE ?", (f"strict-scan-input-v2:{digest}:43:%",)).fetchone()
        assert row
        data = json.loads(row[0])
        page = source[43]
        ir = perception.LocalOnnxPerception().extract_page(page, data["lines"], data["areas"], page_number=43)
        plate, = [block for block in ir.blocks if block.kind == "table_plate"]
        assert plate.column_index == 0 and plate.evidence["coalesced_count"] == 49
        assert "TABLE IX" in plate.source_text and len(plate.evidence["ocr_boxes"]) > 49
        assert [block.kind for block in ir.blocks if block.column_index == 1] == [
            "figure", "caption", "paragraph", "paragraph", "paragraph"]
        fragment, failed, placed, meta = reflow.translate_and_render_scan_ir(
            page, ir, SimpleNamespace(translate=mock_chinese))
        with fragment, fitz.open(stream=fragment.tobytes(), filetype="pdf") as saved:
            assert not failed and len(saved) == 1 and meta["columns"] == 2
            assert len(placed) == len(ir.blocks)
            assert fitz.Pixmap(plate.crop_png).digest in {image["digest"] for image in saved[0].get_image_info(hashes=True)}
            assert "磁" in saved[0].get_text(clip=fitz.Rect(306, 340, 612, 792))
