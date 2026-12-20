"""Regression tests for v0.35.4 class-level fixes (R1–R5)."""
from __future__ import annotations

from types import SimpleNamespace

import pymupdf as fitz
import pytest

from babeldoc.format.pdf.document_il import (
    Box,
    Page,
    PdfCharacter,
    PdfFormula,
    PdfParagraph,
    PdfParagraphComposition,
    PdfSameStyleUnicodeCharacters,
    PdfStyle,
    VisualBbox,
)


# ---------------------------------------------------------------------------
# R1: Rotated full-page table detection & upright caption translation
# ---------------------------------------------------------------------------
def _reload(doc):
    return fitz.open(stream=doc.tobytes(), filetype="pdf")


def _make_rotated_table_pdf():
    # Create a genuine /Rotate 90 landscape table sheet (exact APS geometry):
    # unrotated mediabox is 612x792; set_rotation(90) rotates 90 deg CW so display is 792x612.
    # Landscape text is drawn with rotate=90 in unrotated space -> upright horizontal after remove_rotation().
    doc = fitz.open()
    pg = doc.new_page(width=612, height=792)
    pg.insert_text((62, 742), "TABLE III. Experimental spin Hall angles. SP = spin pumping.", fontsize=9, rotate=90)
    pg.draw_line((86, 48), (86, 745), color=(0, 0, 0), width=1.0)
    for row in range(25):
        x = 104 + row * 16
        pg.insert_text((x, 730), f"Mat{row}   295   10.5   0.05   NL   Ref (2015)", fontsize=8.5, rotate=90)
    pg.draw_line((520, 48), (520, 745), color=(0, 0, 0), width=1.0)
    pg.insert_text((540, 140), "(Table continued)", fontsize=8.5, rotate=90)
    # Portrait-oriented margin footer in unrotated space -> vertical along left edge in display space
    pg.insert_text((52, 768), "Rev. Mod. Phys., Vol. 87, 2015", fontsize=8)
    pg.set_rotation(90)
    reloaded = _reload(doc)
    doc.close()
    return reloaded


def test_r1_rotated_fullpage_table_detection_and_translation():
    from linguafloat.document_rotated_tables import build_rotated_table_page, is_rotated_fullpage_table

    with _make_rotated_table_pdf() as doc:
        page = doc[0]
        assert page.rotation == 90
        areas = [{"kind": "table", "box": [48.0, 70.0, 745.0, 522.0]}]
        # Even when DocLayout's table box bleeds slightly upward above the actual top rule (y=86),
        # _refine_table_top snaps table_box.y0 to the rule so the full caption is captured.
        # Positive: rotated + >=45% table + translate_tables=False
        assert is_rotated_fullpage_table(page, areas, translate_tables=False) is True
        # Negative 1: translate_tables=True must NOT take shortcut
        assert is_rotated_fullpage_table(page, areas, translate_tables=True) is False
        # Negative 2: small table (<45%) must NOT take shortcut
        assert is_rotated_fullpage_table(page, [{"kind": "table", "box": [48.0, 84.0, 300.0, 220.0]}], translate_tables=False) is False

        calls = []
        class StubTranslator:
            control = None
            location = ""
            def translate_fragment(self, text, context, part=""):
                calls.append(text)
                if "TABLE III" in text:
                    return "表 III. 实验自旋霍尔角。SP = 自旋泵浦。"
                if "Table continued" in text:
                    return "（续表）"
                return text

        job = SimpleNamespace(target="zh-Hans", relayout_only=False, chinese_font="", latin_font="")
        with build_rotated_table_page(doc, 0, areas, StubTranslator(), job) as frag:
            assert len(frag) == 1
            out_pg = frag[0]
            assert out_pg.rotation == 0
            assert out_pg.rect == fitz.Rect(0, 0, 792, 612)
            out_text = out_pg.get_text()
            assert "表 III." in out_text
            assert "续表" in out_text
            # Original table content & vertical margin footer stay intact
            assert "Mat0" in out_text and "Mat24" in out_text
            assert "Rev. Mod. Phys." in out_text
            assert len(calls) == 2


def test_r1_non_rotated_page_never_treated_as_rotated_table():
    from linguafloat.document_rotated_tables import is_rotated_fullpage_table

    with fitz.open() as doc:
        pg = doc.new_page(width=792, height=612)
        areas = [{"kind": "table", "box": [40.0, 60.0, 750.0, 560.0]}]
        assert is_rotated_fullpage_table(pg, areas, translate_tables=False) is False


# ---------------------------------------------------------------------------
# R2: Cross-line wrapped inline formula in table_caption / figure_caption
# ---------------------------------------------------------------------------
def _make_char(ch, x0, y0, x1, y1, fs=9.0, xobj=0):
    box = Box(x0, y0, x1, y1)
    return PdfCharacter(
        char_unicode=ch,
        box=box,
        visual_bbox=VisualBbox(box=Box(x0, y0, x1, y1)),
        pdf_style=PdfStyle(font_id="F1", font_size=fs),
        vertical=False,
        xobj_id=xobj,
    )


@pytest.mark.parametrize("label", ["table_caption", "figure_caption", "plain text"])
def test_r2_unfold_inline_wrap_supports_captions(label):
    from linguafloat.document_formula_boundaries import unfold_inline_wrap

    # Simulate "18 ×" at right edge of line 1 and "10^8 cm^-1 (" at left edge of line 2
    chars = [
        _make_char("1", 542.8, 723.0, 547.3, 732.0, 9.0),
        _make_char("8", 547.3, 723.0, 551.8, 732.0, 9.0),
        _make_char(" ", 551.8, 723.0, 553.8, 732.0, 9.0, xobj=None),
        _make_char("×", 553.8, 723.0, 560.0, 732.0, 9.0),
        _make_char("1", 52.0, 713.0, 56.5, 722.0, 9.0),
        _make_char("0", 56.5, 713.0, 61.0, 722.0, 9.0),
        _make_char("8", 61.0, 716.1, 64.2, 722.4, 6.3),
        _make_char("c", 67.7, 713.0, 71.6, 722.0, 9.0),
        _make_char("m", 71.6, 713.0, 78.6, 722.0, 9.0),
    ]
    formula = PdfFormula(
        box=Box(52.0, 711.4, 560.0, 732.0),
        pdf_character=chars,
        pdf_curve=[],
        pdf_form=[],
        is_corner_mark=True,  # Merged cross-line formula with superscript (e.g. 18 x 10^8) can inherit corner flag
        x_offset=0,
        y_offset=0,
        x_advance=0,
    )
    para = PdfParagraph(
        box=Box(52.2, 691.1, 562.0, 742.0),
        layout_label=label,
        vertical=False,
        pdf_style=PdfStyle(font_id="F1", font_size=9.0),
    )
    unit = SimpleNamespace(formular=formula, box_cache="x", height_cache="x", width_cache="x")
    unfolded = unfold_inline_wrap(unit, para, 9.0)
    assert unfolded is not unit
    # Unfolded width must collapse from ~508pt down to < 60pt on one single baseline!
    assert (unfolded.formular.box.x2 - unfolded.formular.box.x) < 60.0
    assert unfolded.formular.is_corner_mark is False


def test_r2_unfold_inline_wrap_skips_non_prose_title():
    from linguafloat.document_formula_boundaries import unfold_inline_wrap

    chars = [
        _make_char("1", 542.8, 723.0, 547.3, 732.0, 9.0),
        _make_char("8", 547.3, 723.0, 551.8, 732.0, 9.0),
        _make_char("1", 52.0, 713.0, 56.5, 722.0, 9.0),
        _make_char("0", 56.5, 713.0, 61.0, 722.0, 9.0),
    ]
    formula = PdfFormula(box=Box(52.0, 713.0, 551.8, 732.0), pdf_character=chars, pdf_curve=[], pdf_form=[], is_corner_mark=False)
    para = PdfParagraph(box=Box(52.0, 691.0, 560.0, 742.0), layout_label="title", vertical=False)
    unit = SimpleNamespace(formular=formula)
    assert unfold_inline_wrap(unit, para, 9.0) is unit


# ---------------------------------------------------------------------------
# R3: External link anchors (duplicate URL, CrossMark badge, ORCID authors)
# ---------------------------------------------------------------------------
def test_r3_duplicate_url_and_margin_link_restoration():
    from linguafloat.document_link_anchors import restore

    doi = "https://doi.org/10.1038/s41567-025-02822-y"
    journal_url = "http://www.nature.com/naturephysics"
    with fitz.open() as src, fitz.open() as dst:
        sp = src.new_page(width=595, height=792)
        dp = dst.new_page(width=595, height=792)
        # Header DOI (same on both, already linked on dst)
        sp.insert_text((390, 40), doi, fontsize=8)
        dp.insert_text((390, 40), doi, fontsize=8)
        hdr_rect = sp.search_for(doi)[0]
        sp.insert_link({"kind": fitz.LINK_URI, "from": hdr_rect, "uri": doi})
        dp.insert_link({"kind": fitz.LINK_URI, "from": hdr_rect, "uri": doi})
        # Body DOI (shifted downward on dst because of Chinese reflow)
        sp.insert_text((300, 600), doi, fontsize=8)
        dp.insert_text((300, 635), doi, fontsize=8)
        sp.insert_link({"kind": fitz.LINK_URI, "from": sp.search_for(doi)[1], "uri": doi})
        # Bottom-margin journal link translated on dst
        sp.insert_text((40, 765), "Nature Physics", fontsize=8)
        dp.insert_text((40, 765), "自然·物理学", fontsize=8, fontname="china-s")
        sp.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(39, 756, 100, 770), "uri": journal_url})
        fitz.JM_refresh_links(sp._pdf_page())
        fitz.JM_refresh_links(dp._pdf_page())

        added = restore(sp, dp)
        fitz.JM_refresh_links(dp._pdf_page())
        assert added == 2
        uris = [l.get("uri") for l in dp.get_links()]
        assert uris.count(doi) == 2
        assert uris.count(journal_url) == 1


def test_r3_orcid_author_block_frontmatter_detection():
    from linguafloat.document_frontmatter import plan_frontmatter

    with fitz.open() as doc:
        pg = doc.new_page(width=595, height=792)
        # Left margin dates column
        pg.insert_text((40, 215), "Received: 7 August 2024", fontsize=8.5)
        pg.insert_text((40, 235), "Accepted: 10 February 2025", fontsize=8.5)
        # Right column authors with 2 ORCID links
        pg.insert_text((220, 215), "Bei Jiang 1,2, Mingzhe Hu 1,2", fontsize=9.2)
        pg.insert_text((220, 232), "Gexing Qu 1,2, Tian Qian 1", fontsize=9.2)
        pg.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(262, 206, 270, 218), "uri": "http://orcid.org/0009-0001-2476-1133"})
        pg.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(338, 206, 346, 218), "uri": "http://orcid.org/0009-0001-1104-7600"})
        fitz.JM_refresh_links(pg._pdf_page())
        # Body text below
        pg.insert_text((220, 310), "Altermagnetism is a recently discovered unconventional magnetic phase with spin-split bands.", fontsize=10)

        plans = plan_frontmatter(pg)
        authors = [p for p in plans if p["kind"] == "authors"]
        assert len(authors) == 1
        box = authors[0]["box"]
        # Must cover authors (x >= 218) and NEVER swallow the left-margin dates (x <= 160)!
        assert box[0] >= 215.0
        assert authors[0].get("restore_links") is True


# ---------------------------------------------------------------------------
# R4: Recurring bottom-margin journal footers
# ---------------------------------------------------------------------------
def test_r4_recurring_footers_detects_year_and_linked_journal_footers():
    from linguafloat.document_running_header import recurring_footers, restore_footer_links

    with fitz.open() as doc:
        for i in range(4):
            pg = doc.new_page(width=612, height=792)
            pg.insert_text((52, 400), f"Unique body sentence on page {i + 1}.", fontsize=10)
            pg.insert_text((52, 768), "Rev. Mod. Phys., Vol. 87, No. 4, October-December 2015", fontsize=8)
            pg.insert_text((450, 768), "Nature Physics", fontsize=8)
            pg.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(449, 758, 510, 772), "uri": "http://www.nature.com/naturephysics"})
            fitz.JM_refresh_links(pg._pdf_page())
        found = recurring_footers(doc)
        assert set(found.keys()) == {0, 1, 2, 3}
        texts = {t for _, t in found[0]}
        assert "Rev. Mod. Phys., Vol. 87, No. 4, October-December 2015" in texts
        assert "Nature Physics" in texts

        # Verify link restoration onto a fresh target page
        with fitz.open() as target_doc:
            tp = target_doc.new_page(width=612, height=792)
            added = restore_footer_links(doc[0], tp, [b for b, _ in found[0]])
            fitz.JM_refresh_links(tp._pdf_page())
            assert added == 1
            assert any(l.get("uri") == "http://www.nature.com/naturephysics" for l in tp.get_links())


# ---------------------------------------------------------------------------
# R5: Synthetic seam whitespace tolerance & split single-line titles
# ---------------------------------------------------------------------------
def test_r5_merge_synthetic_seam_tolerates_outer_whitespace():
    from linguafloat.document_scientific import _merge_synthetic_seam

    assert _merge_synthetic_seam("<style id='1'>值为</style> ", "<style id='1'>5.3</style>", ["<style id='1'>"]) == "<style id='1'>值为 5.3</style>"
    assert _merge_synthetic_seam("<style id='1'>值为</style>", " <style id='1'>5.3</style>", ["<style id='1'>"]) == "<style id='1'>值为 5.3</style>"
    assert _merge_synthetic_seam("<style id='1'>值为</style>", "<style id='2'>5.3</style>", ["<style id='1'>"]) == "<style id='1'>值为</style><style id='2'>5.3</style>"


def test_r5_join_split_single_line_titles_merges_same_line_fragments():
    from linguafloat.document_geometry import join_split_single_line_titles

    def make_title(x0, x1, text):
        style = PdfStyle(font_id="F1", font_size=9.0)
        return PdfParagraph(
            box=Box(x0, 146.5, x1, 155.7),
            layout_label="title",
            vertical=False,
            xobj_id=0,
            pdf_style=style,
            unicode=text,
            pdf_paragraph_composition=[
                PdfParagraphComposition(
                    pdf_same_style_unicode_characters=PdfSameStyleUnicodeCharacters(pdf_style=style, unicode=text)
                )
            ],
        )

    p1 = make_title(52.2, 85.6, "4. 直接")
    p2 = make_title(88.9, 272.1, "检测自旋霍尔效应诱导的自旋积")
    p3 = make_title(272.4, 293.8, "累")
    # Unrelated right-column title across a wide gutter (> 20pt) must NOT be merged
    p_right = make_title(315.0, 500.0, "5. 另一栏标题")
    page = Page(page_number=29, pdf_paragraph=[p1, p2, p3, p_right])
    source_lines = [(52.0, 145.0, 294.0, 156.0), (315.0, 145.0, 500.0, 156.0)]

    changes = join_split_single_line_titles(page, source_lines)
    assert len(changes) == 1
    assert len(page.pdf_paragraph) == 2
    assert page.pdf_paragraph[0].unicode == "4. 直接检测自旋霍尔效应诱导的自旋积累"
    assert page.pdf_paragraph[1].unicode == "5. 另一栏标题"


# ---------------------------------------------------------------------------
# Cold-eyes review edge-case & negative-control regression tests (P0/P1/P2)
# ---------------------------------------------------------------------------
def test_r1_rejects_cropped_rotated_and_figure_sheets():
    from linguafloat.document_rotated_tables import is_rotated_fullpage_table

    # 1. Cropped /Rotate 90 page must be rejected so remove_rotation() never shifts cropbox
    with _make_rotated_table_pdf() as doc:
        pg = doc[0]
        pg.set_cropbox(fitz.Rect(20, 30, 590, 760))
        areas = [{"kind": "table", "box": [20.0, 60.0, 700.0, 500.0]}]
        assert is_rotated_fullpage_table(pg, areas, translate_tables=False) is False

    # 2. Rotated full-page figure (kind='figure') must NEVER be hijacked as a table
    with _make_rotated_table_pdf() as doc:
        pg = doc[0]
        fig_areas = [{"kind": "figure", "box": [48.0, 84.0, 745.0, 522.0]}]
        assert is_rotated_fullpage_table(pg, fig_areas, translate_tables=False) is False
        # 3. Table + figure when translate_figures=True must NOT skip graphics enhancer
        mixed = [{"kind": "table", "box": [48.0, 84.0, 745.0, 522.0]}, {"kind": "figure", "box": [50.0, 90.0, 200.0, 200.0]}]
        assert is_rotated_fullpage_table(pg, mixed, translate_tables=False, translate_figures=True) is False


def test_r1_rotated_table_preserves_uri_links_in_upright_coords():
    from linguafloat.document_rotated_tables import build_rotated_table_page

    with _make_rotated_table_pdf() as doc:
        pg = doc[0]
        uri = "https://doi.org/10.1103/RevModPhys.87.1213"
        # Insert link in unrotated space; reload so get_links() returns display coords
        pg.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(200, 120, 220, 220), "uri": uri})
        with _reload(doc) as reloaded:
            src_links = reloaded[0].get_links()
            assert len(src_links) == 1
            src_display_rect = fitz.Rect(src_links[0]["from"])
            areas = [{"kind": "table", "box": [48.0, 84.0, 745.0, 522.0]}]
            job = SimpleNamespace(target="zh-Hans", relayout_only=False, chinese_font="", latin_font="")
            with build_rotated_table_page(reloaded, 0, areas, None, job) as frag:
                out_pg = frag[0]
                out_links = out_pg.get_links()
                assert len(out_links) == 1
                out_rect = fitz.Rect(out_links[0]["from"])
                assert out_pg.rect.contains(out_rect)
                assert abs(out_rect.x0 - src_display_rect.x0) < 1.0
                assert abs(out_rect.y0 - src_display_rect.y0) < 1.0


def test_r1_relayout_only_uses_real_translator_cache_without_typeerror(tmp_path):
    from linguafloat.document_core import DocumentJob, DocumentTranslator, JobControl, JobStore
    from linguafloat.document_rotated_tables import build_rotated_table_page

    pdf_path = tmp_path / "rot_table.pdf"
    with _make_rotated_table_pdf() as doc:
        doc.save(str(pdf_path))

    db_path = tmp_path / "store.sqlite3"
    store = JobStore(db_path)
    ctrl = JobControl()
    prov = {"name": "stub", "model": "stub-model", "base_url": "http://localhost", "kind": "openai_compatible"}
    job = DocumentJob(
        source=str(pdf_path),
        output_dir=str(tmp_path / "out"),
        provider=prov,
        target="zh-Hans",
        relayout_only=True,
        pdf_mode="layout",
    )
    # First warm the cache via translate_fragment with a mocked transport call
    warm_job = DocumentJob(
        source=str(pdf_path),
        output_dir=str(tmp_path / "out_warm"),
        provider=prov,
        target="zh-Hans",
        relayout_only=False,
        pdf_mode="layout",
    )
    warm_tr = DocumentTranslator(warm_job, "dummy-key", store, ctrl, lambda e: None)
    context = (
        "Academic landscape table caption or continuation note. Translate faithfully and concisely "
        "into the target language. Preserve table numbers, technical abbreviations, and math symbols (=, +, *, ±)."
    )
    src_caption = "TABLE III. Experimental spin Hall angles. SP = spin pumping."
    warm_tr._request_online = lambda messages, **kw: "表 III. 实验自旋霍尔角。SP = 自旋泵浦。"
    # Seed directly through the real request() cache path
    def _seed_call(text, ctx):
        msgs = warm_tr.messages(text)
        # Let translate_fragment build its exact canonical messages and cache them via request()
        orig_req = warm_tr.request
        def _fake_online_put(m, **kw):
            key = warm_tr.cache_key(m)
            val = "表 III. 实验自旋霍尔角。SP = 自旋泵浦。"
            store.put(key, val)
            return val
        warm_tr.request = _fake_online_put
        try:
            warm_tr.translate_fragment(text, ctx, part="旋转表注")
        finally:
            warm_tr.request = orig_req
    _seed_call(src_caption, context)

    tr = DocumentTranslator(job, "dummy-key", store, ctrl, lambda e: None)

    warnings = []
    with fitz.open(pdf_path) as doc:
        areas = [{"kind": "table", "box": [48.0, 84.0, 745.0, 522.0]}]
        with build_rotated_table_page(doc, 0, areas, tr, job, warnings=warnings) as frag:
            text = frag[0].get_text()
            assert "实验自旋霍尔角" in text
            # Uncached '(Table continued)' in relayout_only mode degrades cleanly with a warning, no crash
            assert any("旋转表注未译" in w for w in warnings)


def test_r3_orcid_frontmatter_never_swallows_right_column_or_non_first_page():
    from linguafloat.document_frontmatter import plan_frontmatter

    with fitz.open() as doc:
        # Page 1: two-column layout with ORCIDs in left column and body prose in right column
        p0 = doc.new_page(width=595, height=792)
        p0.insert_text((40, 215), "Alice Smith, Bob Jones", fontsize=9.2)
        p0.insert_text((310, 215), "Right column introduction prose that must be translated.", fontsize=9.5)
        p0.insert_text((40, 320), "Main body paragraph of sufficient length for layout detection on page one.", fontsize=10)
        p0.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(90, 206, 98, 218), "uri": "http://orcid.org/0000-0001-0000-0001"})
        p0.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(140, 206, 148, 218), "uri": "http://orcid.org/0000-0001-0000-0002"})
        # Page 2: author information block with ORCIDs must NOT trigger page-1 frontmatter
        p1 = doc.new_page(width=595, height=792)
        p1.insert_text((40, 120), "Author Information: Alice Smith, Bob Jones", fontsize=9.2)
        p1.insert_text((40, 320), "Main body paragraph of sufficient length for layout detection on page two.", fontsize=10)
        p1.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(140, 111, 148, 123), "uri": "http://orcid.org/0000-0001-0000-0001"})
        p1.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(190, 111, 198, 123), "uri": "http://orcid.org/0000-0001-0000-0002"})
        with _reload(doc) as reloaded:
            plans_p0 = [p for p in plan_frontmatter(reloaded[0]) if p["kind"] == "authors"]
            assert len(plans_p0) == 1
            # Right edge must stay inside left column (< 295pt) and NEVER swallow right-column prose at x=310!
            assert plans_p0[0]["box"][2] < 295.0
            plans_p1 = [p for p in plan_frontmatter(reloaded[1]) if p["kind"] == "authors"]
            assert plans_p1 == []


def test_r3_bottom_margin_relocated_footnote_url_binds_to_new_position():
    from linguafloat.document_link_anchors import restore

    url = "https://example.org/supplementary-dataset"
    with fitz.open() as src, fitz.open() as dst:
        sp = src.new_page(width=595, height=792)
        dp = dst.new_page(width=595, height=792)
        # Footnote URL in bottom 10% (y=725) on source
        sp.insert_text((40, 725), url, fontsize=8)
        src_box = sp.search_for(url)[0]
        sp.insert_link({"kind": fitz.LINK_URI, "from": src_box, "uri": url})
        # On target, unrelated translated Chinese occupies old y=725, while URL moved to y=745
        dp.insert_text((40, 725), "补充数据见以下公开仓储链接说明", fontsize=8, fontname="china-s")
        dp.insert_text((40, 745), url, fontsize=8)
        fitz.JM_refresh_links(sp._pdf_page())
        fitz.JM_refresh_links(dp._pdf_page())

        added = restore(sp, dp)
        fitz.JM_refresh_links(dp._pdf_page())
        assert added == 1
        links = dp.get_links()
        assert len(links) == 1
        # Must bind to the relocated URL at y≈745, NOT the unrelated Chinese at y≈725!
        assert links[0]["from"].y0 > 735.0
