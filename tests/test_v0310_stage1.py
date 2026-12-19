"""Regression and invariant tests for Stage 1 (v0.31.0) architectural fixes (B1-B4)."""
from __future__ import annotations

import json
import time
from types import SimpleNamespace as NS

import pymupdf as fitz
import pytest

from linguafloat.api_compat import ApiResponseError
from linguafloat.document_babeldoc_patch import (
    BabelDocPatchTransaction,
    MAX_CMAP_RANGE_SPAN,
    add_cmap_range_guards,
)
from linguafloat.document_core import DocumentError, JobControl
from linguafloat.document_layout import font_scales
from linguafloat.document_quantities import assess
from linguafloat.document_scan_layout import (
    _is_author_byline,
    _is_author_year_ref_line,
    build_regions,
    translate_scan_page,
)


# ---------------------------------------------------------------------------
# B1: Backported GHSA-m8gf-v64p-gfmg CMap range bounds guards
# ---------------------------------------------------------------------------

def test_b1_cmap_guards_block_dos_and_keep_valid_ranges():
    from babeldoc.format.pdf.babelpdf import cmap as bcmap
    from babeldoc.format.pdf.new_parser.runtime import to_unicode_parser_runtime as tup

    class FakeUnicodeMap:
        def __init__(self):
            self.entries = {}

        def add_cid2unichr(self, cid, val):
            self.entries[cid] = val

    tx = BabelDocPatchTransaction()
    add_cmap_range_guards(tx, max_span=256)
    with tx:
        um = FakeUnicodeMap()
        t0 = time.monotonic()
        # 4-billion-span malicious cidrange + valid 3-entry cidrange
        tup._apply_cidrange(um, [
            b"\x00\x00\x00\x00", b"\xff\xff\xff\xff", 1,
            b"\x00\x41", b"\x00\x43", 10,
        ])
        assert time.monotonic() - t0 < 0.5
        assert um.entries == {10: b"\x00\x41", 11: b"\x00\x42", 12: b"\x00\x43"}

        um2 = FakeUnicodeMap()
        t0 = time.monotonic()
        tup._apply_bfrange(um2, [
            b"\x00\x00\x00\x00", b"\xff\xff\xff\xff", b"\x00\x41",
            b"\x00\x01", b"\x00\x03", b"\x00\x61",
        ])
        assert time.monotonic() - t0 < 0.5
        assert um2.entries == {1: b"\x00\x61", 2: b"\x00\x62", 3: b"\x00\x63"}

        # Legacy babelpdf.cmap.propagation guard (takes 3-tuples of ASCII-hex blobs + base CID)
        t0 = time.monotonic()
        out = bcmap.propagation(
            [(b"00000000", b"FFFFFFFF", 1), (b"0001", b"0003", 10)],
            [],
        )
        assert time.monotonic() - t0 < 0.5
        assert out[0] == {b"\x00\x01": 10, b"\x00\x02": 11, b"\x00\x03": 12}

    # Restored cleanly on exit
    assert MAX_CMAP_RANGE_SPAN == 65536


def test_b1_document_rapidocr_accepts_310_rotated_180_arg():
    import numpy as np
    from linguafloat.document_ocr import DocumentRapidOCR

    engine = DocumentRapidOCR.__new__(DocumentRapidOCR)
    engine.return_single_char_box = False
    seen = {}

    def fake_cal(img, dt_boxes, rec_res, single_char, rotated_180=None):
        seen["rotated_180"] = rotated_180
        return rec_res

    engine.cal_rec_boxes = fake_cal
    quad = np.array([[0, 0], [10, 0], [10, 10], [0, 10]], np.float32)
    rec = NS(word_results=[[("hello", 0.99, quad)], []])
    out = engine.calc_word_boxes([], np.array([quad, quad]), rec, [True, False])
    assert seen["rotated_180"] == [True, False]
    assert len(out) == 2 and out[0][0][0] == "hello" and out[1] == ()


# ---------------------------------------------------------------------------
# B2: Formula fragment chunking, timeout bisection, and wall-clock deadline
# ---------------------------------------------------------------------------

def _make_formula_ti(n_fragments: int):
    from babeldoc.format.pdf.document_il.midend.il_translator import FormulaPlaceholder

    parts = []
    placeholders = []
    for i in range(n_fragments):
        parts.append("The signal near the alpha peak shows strong coupling ")
        if i + 1 < n_fragments:
            tok = f"{{v{i + 1}}}"
            parts.append(tok)
            p = FormulaPlaceholder(
                placeholder_id=i + 1,
                placeholder=tok,
                regex_pattern=tok,
                formula=None,
            )
            placeholders.append(p)
    return NS(unicode="".join(parts), placeholders=placeholders)


def test_b2_formula_segments_chunked_and_bisected_on_timeout():
    from linguafloat.document_scientific import translate_formula_segments

    ti = _make_formula_ti(9)
    seen_chunk_sizes = []
    timeout_once = {"done": False}

    class FakeTranslator:
        def __init__(self):
            self.job = NS(target="zh-Hans", relayout_only=False)
            self.control = JobControl()
            self.store = NS(get=lambda *a: None, put=lambda *a: None, discard=lambda *a: None)

        def messages(self, text):
            return [{"role": "system", "content": "sys"}, {"role": "user", "content": text}]

        def cache_key(self, msgs):
            return str(msgs)

        def request(self, messages, *, budget=None, part="", recover_transport=False):
            payload = json.loads(messages[1]["content"])
            frags = payload["fragments"]
            seen_chunk_sizes.append(len(frags))
            # Simulate a timeout on the very first multi-item chunk so bisection triggers
            if not timeout_once["done"] and len(frags) > 1:
                timeout_once["done"] = True
                raise DocumentError("[公式旁文字补译失败] 公式旁文字补译 请求超时或连接断开，已保留该段原文")
            return json.dumps(
                [{"id": f["id"], "output": "阿尔法峰附近的信号显示强耦合"} for f in frags],
                ensure_ascii=False,
            )

    result = translate_formula_segments(ti, FakeTranslator())
    # Must chunk into <= 5 items per call (initial 9 -> chunks <= 5, and bisection splits the timed-out chunk)
    assert max(seen_chunk_sizes) <= 5
    assert any(size < seen_chunk_sizes[0] for size in seen_chunk_sizes[1:])
    for i in range(1, 9):
        assert f"{{v{i}}}" in result


def test_b2_formula_segments_respects_wall_clock_deadline():
    from linguafloat.document_scientific import translate_formula_segments

    ti = _make_formula_ti(8)

    class SlowTranslator:
        formula_repair_deadline = 0.02

        def __init__(self):
            self.job = NS(target="zh-Hans", relayout_only=False)
            self.control = JobControl()
            self.store = NS(get=lambda *a: None, put=lambda *a: None, discard=lambda *a: None)
            self.calls = 0

        def messages(self, text):
            return [{"role": "system", "content": "sys"}, {"role": "user", "content": text}]

        def cache_key(self, msgs):
            return str(msgs)

        def request(self, messages, *, budget=None, part="", recover_transport=False):
            self.calls += 1
            time.sleep(0.05)
            payload = json.loads(messages[1]["content"])
            return json.dumps(
                [{"id": f["id"], "output": "阿尔法峰附近的信号显示强耦合"} for f in payload["fragments"]],
                ensure_ascii=False,
            )

    t = SlowTranslator()
    with pytest.raises(DocumentError, match="耗时已达上限"):
        translate_formula_segments(ti, t)
    # Stopped after first chunk exceeded deadline instead of continuing all chunks
    assert t.calls == 1


# ---------------------------------------------------------------------------
# B3: Compact non-title table cell font_scales floor
# ---------------------------------------------------------------------------

def test_b3_font_scales_keeps_6pt_default_and_allows_compact_4_8pt():
    from linguafloat.document_pdf import check_layout_paragraph

    default_sizes = [round(7.0 * s, 2) for s in font_scales(7.0)]
    assert min(default_sizes) >= 6.0
    compact_sizes = [round(7.0 * s, 2) for s in font_scales(7.0, min_size=4.8)]
    assert min(compact_sizes) >= 4.8
    assert any(s < 6.0 for s in compact_sizes)

    # Normal paragraph at 5.2pt must STILL be rejected by check_layout_paragraph
    normal_p = NS(unicode="正文段落", scale=5.2 / 7.5, pdf_style=NS(font_size=7.5))
    with pytest.raises(DocumentError, match="PDF 字号过小"):
        check_layout_paragraph(normal_p, [object()], page_number=1)

    # Authorized compact CJK table cell at 5.2pt is accepted via explicit floor_override
    compact_p = NS(
        unicode="GenBank 编号",
        scale=5.2 / 7.5,
        pdf_style=NS(font_size=7.5),
    )
    check_layout_paragraph(compact_p, [object()], page_number=5, floor_override=4.8)


# ---------------------------------------------------------------------------
# B4: Subscripts, every-Nth idiom, scan fences, references, author byline,
#     acronym title fallback, and transient empty translation retry
# ---------------------------------------------------------------------------

def test_b4_quantities_subscripts_and_every_nth():
    # Chemical formula subscript normalization (NaHCO3 <-> NaHCO₃)
    err, _ = assess(
        "neutralized with NaHCO3 prior to reduction overnight",
        "在过夜还原之前用 NaHCO₃ 中和",
    )
    assert err == ""
    # Wrong chemical stoichiometry still caught!
    err_bad, _ = assess("neutralized with NaHCO₃", "用 NaHCO₂ 中和")
    assert "数值发生变化" in err_bad
    # Idiomatic "every 5th" -> "每5个...中有1个"
    err_nth, _ = assess(
        "PMII is acetylated at every 5th galacturonic acid residue in average.",
        "平均每5个半乳糖醛酸残基中有1个被乙酰化。",
    )
    assert err_nth == ""


def test_b4_scan_fences_abandon_headers_padded_figures_and_author_year_refs():
    def _line(page, text, x, y, size=9):
        page.insert_text((x, y), text, fontsize=size)
        box = list(page.search_for(text)[-1])
        return dict(text=text, box=box, confidence=0.99, horizontal=True)

    with fitz.open() as doc:
        page = doc.new_page(width=600, height=840)
        header = _line(page, "Characterization of a biologically active pectin", 200, 58)
        axis = _line(page, "ppm", 290, 363)
        ref_h = _line(page, "REFERENCES", 54, 480)
        ref1 = _line(page, "Blakeney, A.B. & Stone, B.A. (1985). Methylation of sugars.", 54, 510)
        ref2 = _line(page, "Cartier, N., Chambat, G. & Joseleau, J. (1987). Arabinogalactan.", 54, 526)
        # Right column reference continuation (well clear of the figure)
        ref3 = _line(page, "Miller, G.L. (1959). Use of dinitrosalicylic acid reagent.", 320, 480)
        ref4 = _line(page, "Paulsen, B.S. (1978). Structure of polysaccharides.", 320, 496)

        # Figure box ends at y1=361.5, axis label sticks out by 1.5pt
        areas = [
            dict(label="abandon", confidence=0.88, box=[195, 48, 450, 66]),
            dict(label="figure", confidence=0.97, box=[130, 100, 460, 362]),
            dict(label="title", confidence=0.90, box=[50, 470, 140, 488]),
            dict(label="plain text", confidence=0.98, box=[50, 498, 295, 540]),
            dict(label="plain text", confidence=0.97, box=[315, 468, 565, 515]),
        ]
        regions = build_regions(page, "scan_image", [header, axis, ref_h, ref1, ref2, ref3, ref4], areas)
        untranslated = [r for r in regions if r.get("reason") and not r.get("preserved")]
        assert untranslated == [], f"Unexpected untranslated regions: {untranslated}"
        preserved_texts = " ".join(r.get("text", "") for r in regions if r.get("preserved"))
        assert "Blakeney" in preserved_texts
        assert "Miller" in preserved_texts

    assert _is_author_year_ref_line("Christensen, B.E., Smidsrød, O. (1993). Depolymerization.")
    assert _is_author_byline("Anne Berit Samuelsen, Berit Smestad Paulsen, Jens Kristian Wold & Svein H. Knutsen")
    assert not _is_author_byline("PMII was isolated from Plantago major L. as described by Samuelsen et al.")


def test_b4_scan_acronym_title_preserved_when_expanded_translation_overflows():
    with fitz.open() as doc:
        page = doc.new_page(width=400, height=200)
        page.insert_text((50, 60), "HPAEC-PAD", fontsize=10)
        box = list(page.search_for("HPAEC-PAD")[-1])
        line = dict(text="HPAEC-PAD", box=box, confidence=0.999, horizontal=True)
        region = dict(
            text="HPAEC-PAD",
            box=list(fitz.Rect(box) + (-1.5, -1.5, 1.5, 1.5)),
            lines=[line],
            reason="",
            label="title",
        )
        t = NS(
            job=NS(target="zh-Hans", chinese_font="", latin_font="", skip_references=False),
            control=JobControl(),
            translate=lambda _: "高效阴离子交换色谱脉冲安培检测分析系统方法说明文字过长无法排入",
        )
        out, retained, placed = translate_scan_page(
            doc, 0, "scan_image", NS(regions=lambda *a: [region]), "test", t, lambda _: None
        )
        with out:
            assert placed == []
            assert len(retained) == 1
            assert retained[0]["status"] == "preserved"


def test_b4_core_retries_transient_empty_translation_once(tmp_path):
    from linguafloat.document_core import DocumentTranslator

    calls = {"n": 0}
    saved = {}

    class FlakyAdapter:
        def validate_request(self):
            return None

        def request(self, messages, on_response=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise ApiResponseError("模型没有返回翻译结果（空译文或仅返回推理/工具内容）。")
            return NS(text="翻译成功")

    t = DocumentTranslator.__new__(DocumentTranslator)
    t.adapter = FlakyAdapter()
    t.provider = {"api_mode": "responses", "base_url": "https://example.invalid"}
    t._key = "k"
    t.control = JobControl()
    t.gate = NS(acquire=lambda *a, **k: "tok", release=lambda *a, **k: None, success=lambda: None)
    t.store = NS(put=lambda k, v: saved.__setitem__(k, v), record_usage=lambda *a, **k: None)
    t.job = NS(id="j1")
    t.lock = __import__("threading").Lock()
    t.fatal_error = None
    t.calls = 0
    t.token_usage = {"unreported_requests": 0}
    t._network = NS(metrics={}, failure_stage=None)
    t.emit = lambda *a, **k: None
    t.trace_request = lambda *a, **k: None
    t.usage = lambda: None
    t.record_tokens = lambda raw: None
    t.wait = lambda s: None

    result = t._send(
        [{"role": "user", "content": "Hello"}],
        [3],
        False,
        "test",
        "digest-1",
        "R1",
        0.0,
    )
    assert result == "翻译成功"
    assert calls["n"] == 2
