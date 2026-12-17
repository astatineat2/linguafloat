"""Regression tests for v0.30.2 fixes (F1-F4 from live bug-corpus testing)."""
from __future__ import annotations

import inspect
from types import SimpleNamespace

from linguafloat import (
    document_form_clip,
    document_pdf,
    document_references,
)


def test_f1_offpage_exclusion_also_runs_for_form_xobject_glyphs():
    src = inspect.getsource(document_form_clip.visible_form_characters)
    # Ensure offpage_exclusion is invoked in both form is None and form is not None branches
    assert src.count("offpage_exclusion(") >= 2


def test_f2_aps_rmp_author_year_bibliographic_publication():
    samples = [
        "Abanin, D. A., R. V. Gorbachev, K. S. Novoselov, A. K. Geim, and L. S. Levitov, 2011, Phys. Rev. Lett. 107, 096601.",
        "Adagideli, I., and G. E. W. Bauer, 2005, Phys. Rev. Lett. 95, 256602.",
        "Althammer, M., et al., 2013, Phys. Rev. B 87, 224401.",
        "Chen, L., F. Matsukura, and H. Ohno, 2013, Nat. Commun. 4(May), 2055.",
        "Azevedo, A., L. H. Vilela Leão, R. L. Rodriguez-Suarez, A. B. Oliveira, and S. M. Rezende, 2005, J. Appl. Phys. 97, 10C715.",
    ]
    for s in samples:
        assert document_references._bibliographic_entry(s) is True, s

    # Non-bibliographic prose with a year must NOT match
    assert document_references._bibliographic_entry(
        "In 2011, we measured the resistance at 300 K and found no change."
    ) is False


def test_f2_right_aligned_revtex_numbered_anchors_accepted():
    page = SimpleNamespace(number=4, rect=SimpleNamespace(width=612.0, height=792.0))
    # Simulate [1]-[9] at x0=58.6 and [10] shifted left to x0=54.0 (right-aligned REVTeX labels)
    lines = []
    y = 450.0
    for i in range(1, 11):
        x0 = 58.6 if i < 10 else 54.0
        lines.append({
            "text": f"[{i}] A. Author, Phys. Rev. Lett. {70 + i}, {1000 + i} (200{i % 10}).",
            "box": (x0, y, 290.0, y + 9.0),
            "size": 9.0,
            "horizontal": True,
            "bold": False,
        })
        y += 12.0
    cand = document_references._untitled_numbered_candidate(lines, page)
    assert cand is not None
    assert len(cand["groups"]) == 1


def test_f3_inline_note_inside_numbered_references_bridged():
    rows = [
        {"text": "[38] A. Author, Phys. Rev. Lett. 100, 010101 (2008).", "box": (54.0, 200.0, 290.0, 209.0), "size": 9.0, "horizontal": True},
        {"text": "[39] See Supplemental Material at [url] for details.", "box": (54.0, 220.0, 290.0, 229.0), "size": 9.0, "horizontal": True},
        {"text": "[40] B. Author, Phys. Rev. B 92, 155138 (2015).", "box": (54.0, 240.0, 290.0, 249.0), "size": 9.0, "horizontal": True},
    ]
    assert document_references._numbered_body_after_citations(rows) is None


def test_f4_batch_llm_translate_enables_adaptive_timeout_split():
    src = inspect.getsource(document_pdf._translate_layout_pdf)
    assert "adaptive=is_batch" in src
    assert "kwargs.get(\"adaptive\") and isinstance(exc, DocumentRequestError) and exc.timeout" in src


def test_f5_show_source_region_direct_clip_fallback_preserves_glyphs():
    from linguafloat import document_clip
    src = inspect.getsource(document_clip.show_source_region)
    assert "_same_glyphs(expected, g_all)" in src
    assert "cp.get_text().split() == src_page.get_text(clip=keep).split()" in src


def test_f6_repair_request_converts_recoverable_timeout_to_local_error():
    from linguafloat import document_core, document_scientific

    class _TimeoutTranslator:
        def request(self, messages, **kwargs):
            assert kwargs.get("recover_transport") is True
            raise document_core.DocumentRequestError(
                "timeout",
                timeout=True,
                details={"error_type": "APITimeoutError"},
            )

    import pytest
    with pytest.raises(document_core.DocumentError) as exc_info:
        document_scientific._repair_request(_TimeoutTranslator(), [], budget=[1], part="公式间文字补译")
    assert not isinstance(exc_info.value, document_core.DocumentRequestError)
    assert "公式旁文字补译失败" in str(exc_info.value)
