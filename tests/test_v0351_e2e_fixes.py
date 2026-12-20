"""v0.35.1 regression tests for real E2E findings:
1. Installer [InstallDelete] wipes stale document-runtime and _internal on in-place upgrade.
2. document_engine selects highest PEP 440 version if duplicate dist-info coexists.
3. document_contents handles cap-height vs ascender boundary jitter and detached page numbers.
4. LayoutPolicy.release_chunk_memory clears finished chunk Page references and PDFCreater.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

from babeldoc.format.pdf.document_il import Box

from linguafloat import document_engine
from linguafloat.document_contents import entries, split_contents
from linguafloat.document_layout import LayoutPolicy


def test_installer_clears_embedded_runtimes_on_upgrade():
    """LinguaFloat.iss must clear document-runtime and _internal before extracting new files."""
    iss = (Path(__file__).resolve().parents[1] / "scripts" / "installer" / "LinguaFloat.iss").read_text(
        encoding="utf-8"
    )
    assert "[InstallDelete]" in iss
    install_del_pos = iss.index("[InstallDelete]")
    files_pos = iss.index("[Files]")
    assert install_del_pos < files_pos
    block = iss[install_del_pos:files_pos]
    assert 'Name: "{app}\\document-runtime"' in block
    assert 'Name: "{app}\\' + '_internal"' in block


def test_highest_installed_version_prefers_newest_when_duplicate_dist_info(monkeypatch):
    """If stale babeldoc-0.6.2.dist-info coexists with 0.6.4, highest version must win."""
    fake_dists = [
        SimpleNamespace(metadata={"Name": "BabelDOC"}, version="0.6.2"),
        SimpleNamespace(metadata={"Name": "BabelDOC"}, version="0.6.4"),
    ]
    monkeypatch.setattr(document_engine, "distributions", lambda: fake_dists)
    assert document_engine.installed_babeldoc_version() == "0.6.4"


def test_contents_handles_cap_height_jitter_and_detached_page_numbers():
    """TOC entries must not drop top rows with 1.6pt cap-height offset or detached right page numbers."""
    page_numbers = {
        1214: "introductionspinhalleffects",
        1215: "overviewspinhallanomaloushallandmottpolarimetry",
    }
    # Case 1: top row word bbox y2=707.8 (mid=703.3) vs tightened paragraph box y2=701.7 (1.6pt below mid)
    words_jitter = [
        ("Cancellation", (52.0, 698.8, 120.0, 707.8)),
        ("overview", (125.0, 698.8, 180.0, 707.8)),
        ("1215", (279.0, 698.8, 297.0, 707.8)),
        ("I.", (52.0, 687.8, 60.0, 696.8)),
        ("Introduction", (65.0, 687.8, 130.0, 696.8)),
        ("1214", (279.0, 687.8, 297.0, 696.8)),
        ("II.", (52.0, 676.8, 63.0, 685.8)),
        ("Overview", (68.0, 676.8, 120.0, 685.8)),
        ("1215", (279.0, 676.8, 297.0, 685.8)),
    ]
    # Monotonic page numbers check (1214, 1215, 1215)
    words_jitter[2] = ("1214", (279.0, 698.8, 297.0, 707.8))
    words_jitter[1] = ("introduction", (125.0, 698.8, 180.0, 707.8))
    words_jitter[0] = ("I.", (52.0, 698.8, 60.0, 707.8))
    words_jitter[3] = ("II.", (52.0, 687.8, 63.0, 696.8))
    words_jitter[4] = ("Overview", (68.0, 687.8, 120.0, 696.8))
    words_jitter[5] = ("1215", (279.0, 687.8, 297.0, 696.8))
    words_jitter[6] = ("A.", (62.0, 676.8, 72.0, 685.8))
    words_jitter[7] = ("SpinHall", (76.0, 676.8, 120.0, 685.8))
    words_jitter[8] = ("1215", (279.0, 676.8, 297.0, 685.8))
    tight_box = Box(x=52.0, y=676.8, x2=297.5, y2=701.7)
    res = entries(words_jitter, tight_box, page_numbers)
    assert len(res) == 3

    # Case 2: detached right-aligned page numbers (titles end at x2=260, numbers at 279..297)
    def make_char(ch, x0, y0, x1, y1):
        return SimpleNamespace(char_unicode=ch, box=Box(x=x0, y=y0, x2=x1, y2=y1))

    chars = [
        make_char("I", 52.0, 78.0, 58.0, 86.0),
        make_char("I", 52.0, 67.0, 60.0, 75.0),
        make_char("A", 62.0, 56.0, 70.0, 64.0),
    ]
    part = SimpleNamespace(
        pdf_line=None,
        pdf_same_style_characters=SimpleNamespace(pdf_character=chars, box=Box(x=52.0, y=56.0, x2=260.0, y2=86.0)),
        pdf_formula=None,
    )
    para = SimpleNamespace(
        box=Box(x=52.0, y=56.0, x2=260.0, y2=86.0),
        vertical=False,
        pdf_paragraph_composition=[part],
        first_line_indent=True,
        unicode="I. Introduction II. Overview A. SpinHall",
        debug_id="p16",
    )
    words_detached = [
        ("I.", (52.0, 77.8, 60.0, 86.8)),
        ("Introduction", (65.0, 77.8, 130.0, 86.8)),
        ("1214", (279.0, 77.8, 297.0, 86.8)),
        ("II.", (52.0, 66.7, 63.0, 75.7)),
        ("Overview", (68.0, 66.7, 120.0, 75.7)),
        ("1215", (279.0, 66.7, 297.0, 75.7)),
        ("A.", (62.0, 55.7, 72.0, 64.7)),
        ("SpinHall", (76.0, 55.7, 120.0, 64.7)),
        ("1215", (279.0, 55.7, 297.0, 64.7)),
    ]
    page = SimpleNamespace(
        cropbox=SimpleNamespace(box=Box(x=0.0, y=0.0, x2=612.0, y2=792.0)),
        mediabox=None,
        pdf_paragraph=[para],
    )
    changes = split_contents(page, words_detached, page_numbers)
    assert changes == [{"kind": "native_contents_entries", "count": 3}]
    assert len(page.pdf_paragraph) == 3
    # Detached page numbers must NOT be duplicated into cloned title text
    assert all("1214" not in p.unicode and "1215" not in p.unicode for p in page.pdf_paragraph)


def test_release_chunk_memory_frees_page_references_and_creator():
    """release_chunk_memory must drop finished chunk Page refs, font_bindings, and creator."""
    policy = object.__new__(LayoutPolicy)
    policy._page_static_grids = {0: "g0", 20: "g20"}
    policy.continuations = defaultdict(list, {0: ["f0"], 20: ["f20"]})
    policy.source_characters = {0: ["c0"], 20: ["c20"]}
    policy.paragraph_pages = {101: SimpleNamespace(page_number=0), 202: SimpleNamespace(page_number=20)}
    policy.font_bindings = {999: [("F1", 10)]}
    policy.creator = object()

    policy.release_chunk_memory([0])
    assert list(policy.paragraph_pages.keys()) == [202]
    assert policy.font_bindings == {}
    assert policy.creator is None


def test_document_prompts_preserve_author_names_verbatim():
    """Document translation instructions must explicitly forbid transliterating author names."""
    from linguafloat import document_context
    from linguafloat.document_core import DocumentTranslator

    assert "never transliterate author names" in document_context.INSTRUCTIONS
    dummy = object.__new__(DocumentTranslator)
    dummy.job = SimpleNamespace(target="zh-Hans")
    msgs = dummy.messages("Jairo Sinova")
    assert "do not transliterate" in msgs[0]["content"].lower()

