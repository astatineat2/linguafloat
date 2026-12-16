"""Regression tests for Batch 2 (P0 stability): StableId, stage_failures, AST policy key."""
from __future__ import annotations

import copy
from types import SimpleNamespace
import pytest

from linguafloat.document_core import Cancelled, DocumentError
from linguafloat.document_layout import LayoutPolicy
from linguafloat.document_paragraph_id import (
    ParagraphIdentityRegistry,
    ParagraphIdMap,
    ParagraphIdSet,
)
from linguafloat.document_policy_key import (
    ast_module_digest,
    build_layout_policy_key,
    explain_layout_policy_key,
)


def _dummy_paragraph(text="Same heading", box=(10, 20, 100, 40)):
    return SimpleNamespace(
        unicode=text,
        box=SimpleNamespace(x=box[0], y=box[1], x2=box[2], y2=box[3]),
        pdf_paragraph_composition=[],
        debug_id=1,
    )


def test_stable_id_no_collision_for_duplicate_text_and_preserves_copy_and_split():
    reg = ParagraphIdentityRegistry()
    p1 = _dummy_paragraph("Table 1")
    p2 = _dummy_paragraph("Table 1")

    sid1 = reg.get_or_create(p1)
    sid2 = reg.get_or_create(p2)
    assert sid1 != sid2
    assert p1._lf_stable_id == sid1
    assert p2._lf_stable_id == sid2

    # Shallow copy + inherit keeps identical logical ID across both set/map and legacy id(obj) lookups
    p1_copy = copy.copy(p1)
    assert reg.inherit(p1, p1_copy) == sid1

    failed = ParagraphIdSet(reg)
    failed.add(p1)
    assert p1_copy in failed
    assert id(p1_copy) in failed
    assert p2 not in failed

    # Derived split rows receive distinct child IDs with recorded parent lineage
    child0 = copy.copy(p1)
    child1 = copy.copy(p1)
    c0 = reg.derive(p1, child0, 0)
    c1 = reg.derive(p1, child1, 1)
    assert c0 != c1 and c0 != sid1
    assert reg.parent_of(c0) == sid1
    assert reg.parent_of(c1) == sid1

    offsets = ParagraphIdMap(reg)
    offsets[c0] = 10
    assert offsets[child0] == 10
    assert offsets[id(child0)] == 10


def test_retain_error_propagates_cancelled_and_records_structured_stage_failure():
    policy = LayoutPolicy(control=SimpleNamespace())
    page = SimpleNamespace(page_number=2, cropbox=SimpleNamespace(x=0, y=0, x2=600, y2=800))
    para = _dummy_paragraph("Some body text")
    policy.paragraph_pages[policy.pid(para)] = page

    with pytest.raises(Cancelled):
        policy.retain_error(para, Cancelled("user cancelled"), "排版")
    assert len(policy.stage_failures) == 0

    long_msg = "X" * 500
    policy.retain_error(para, DocumentError(long_msg), "字体/排版")
    assert policy.pid(para) in policy.failed_paragraphs
    assert id(para) in policy.failed_paragraphs
    assert len(policy.stage_failures) == 1
    entry = policy.stage_failures[0]
    assert entry["stage"] == "字体/排版"
    assert entry["page"] == 3
    assert entry["paragraph_id"] == policy.pid(para)
    assert entry["error_type"] == "DocumentError"
    assert len(entry["summary"]) <= 160

    # Cross-registry epoch isolation: a paragraph stamped by reg A cannot collide with reg B's p1
    reg_a = ParagraphIdentityRegistry()
    reg_b = ParagraphIdentityRegistry()
    pa = _dummy_paragraph("A")
    pb = _dummy_paragraph("B")
    assert reg_a.get_or_create(pa) != reg_b.get_or_create(pb)
    assert reg_b.get_or_create(pa) != reg_b.get_or_create(pb)

    # Read-only .get() on ParagraphIdMap with default_factory must not insert empty entries
    m = ParagraphIdMap(reg_a, default_factory=set)
    assert m.get(pb, ()) == ()
    assert len(m) == 0


def test_ast_policy_key_ignores_comments_and_whitespace_but_tracks_logic(tmp_path):
    mod = tmp_path / "sample_mod.py"
    mod.write_text("X = 1\ndef f(a):\n    return a + X\n", encoding="utf-8")
    d1 = ast_module_digest(mod)

    # Adding comments and blank lines must NOT invalidate the AST digest
    mod.write_text("# header comment\n\nX = 1  # inline\n\n\ndef f(a):\n    # body comment\n    return a + X\n", encoding="utf-8")
    d2 = ast_module_digest(mod)
    assert d1 == d2

    # Changing a constant or logic MUST invalidate the AST digest
    mod.write_text("X = 2\ndef f(a):\n    return a + X\n", encoding="utf-8")
    d3 = ast_module_digest(mod)
    assert d3 != d1

    k1 = build_layout_policy_key(
        babeldoc_version="0.6.2",
        settings={"skip_references": True},
        reference_boundary={"page": 1},
        skip_references=True,
        modules=("sample_mod",),
        src_dir=tmp_path,
    )
    k2 = build_layout_policy_key(
        babeldoc_version="0.6.3",
        settings={"skip_references": True},
        reference_boundary={"page": 1},
        skip_references=True,
        modules=("sample_mod",),
        src_dir=tmp_path,
    )
    assert k1 != k2
    breakdown = explain_layout_policy_key(
        babeldoc_version="0.6.2",
        settings={"skip_references": True},
        modules=("sample_mod",),
        src_dir=tmp_path,
    )
    assert breakdown["modules"]["sample_mod"] == d3
