"""Stage 2 (v0.32.0) tests: BabelDOC 0.6.4 engine adapter, pdf2zh-next removal, and layout cleanup."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from linguafloat.document_core import DocumentError, JobControl
from linguafloat.document_engine import (
    SUPPORTED_BABELDOC_VERSIONS,
    build_babeldoc_config,
    create_babel_translator,
    engine_runtime_versions,
    verify_babeldoc_contract,
)
from linguafloat.document_layout import LayoutPolicy


def test_s2_babeldoc_contract_passes_on_064_and_rejects_mismatches(monkeypatch):
    ver = verify_babeldoc_contract(check_symbols=True)
    assert ver in SUPPORTED_BABELDOC_VERSIONS
    assert ver == "0.6.4"

    monkeypatch.setattr("linguafloat.document_engine.installed_babeldoc_version", lambda: "0.8.2")
    with pytest.raises(DocumentError, match="版式引擎版本不匹配"):
        verify_babeldoc_contract(check_symbols=False)


def test_s2_engine_adapter_has_no_pdf2zh_next_dependency(tmp_path):
    versions = engine_runtime_versions()
    assert "babeldoc" in versions and versions["babeldoc"] == "0.6.4"
    assert "pdf2zh-next" not in versions

    job = NS(
        source=str(tmp_path / "sample.pdf"),
        source_language="en",
        target="zh-Hans",
        provider={"model": "deepseek-v4.1-flash"},
        bilingual_layout="side_by_side",
    )
    seen = []
    translator = NS(
        gate=NS(maximum=4),
        request=lambda msgs, adaptive=False: (seen.append((msgs, adaptive)), "译文")[1],
    )
    policy = NS(active=NS(batch=True, paragraphs=[1, 2]))

    adapter = create_babel_translator(job=job, translator=translator, policy=policy)
    assert adapter.get_formular_placeholder(3) == ("{v3}", r"{\s*v\s*3\s*}")
    assert adapter.get_rich_text_left_placeholder(2)[0] == "<style id='2'>"
    assert adapter.get_rich_text_right_placeholder(2)[0] == "</style>"
    assert adapter.llm_translate("batch prompt") == "译文"
    assert seen[-1][1] is True
    assert adapter.translate("single line") == "译文"

    cfg = build_babeldoc_config(
        job=job,
        translator=translator,
        policy=policy,
        output=tmp_path,
        pages=[0, 1],
    )
    assert cfg.pages == "1,2"
    assert cfg.no_mono is False
    assert cfg.no_dual is True
    assert cfg.auto_extract_glossary is False
    assert cfg.save_auto_extracted_glossary is False
    assert cfg.remove_non_formula_lines is True
    assert cfg.merge_alternating_line_numbers is True
    assert "pdf2zh_next" not in sys.modules


def test_s2_defer_preserves_guillemet_journal_and_arrow_formula_non_cjk():
    from babeldoc.format.pdf.document_il import Box

    policy = LayoutPolicy(JobControl())
    page = NS(page_number=4)

    for src, cand in (
        ("Food Chemistry: X 12 (2021) 100158", "《Food Chemistry: X》12 (2021) 100158"),
        ("↓ FBS, HbA1c, LDL/", "{v1}FBS、HbA1c、LDL/"),
    ):
        box = Box(10, 10, 80, 18)
        p = NS(unicode=cand, box=box, xobj_id=0, pdf_paragraph_composition=[], scale=1)
        pid = policy.pid(p)
        policy.original_boxes[pid] = box
        policy.source_texts[pid] = src
        policy.defer(None, p, page, [])
        entry = policy.retained_regions[4][-1]
        assert entry.get("kind") == "graphic_source"
        assert entry.get("preserve_reason") == "unchanged_non_cjk"


def test_s2_layout_policy_exit_clears_heavy_source_caches():
    policy = LayoutPolicy(JobControl())
    policy.source_characters[0] = ["heavy"]
    policy.source_lines[0] = ["heavy"]
    policy.source_words[0] = ["heavy"]
    policy.source_structures[0] = {"heavy": True}
    policy.native_blocks[0] = ["heavy"]
    policy.__exit__(None, None, None)
    assert policy.source_characters == {}
    assert policy.source_lines == {}
    assert policy.source_words == {}
    assert policy.source_structures == {}
    assert policy.native_blocks == {}
