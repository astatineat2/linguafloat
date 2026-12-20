"""v0.35.0 regression tests:
1. Hyphenated East-Asian author initials (e.g. C.-W. Chen, Q.-Q. Feng) in AUTHOR & bibliography continuations.
2. Scholarly citation lead-ins ('See, e.g.,', 'For a review, see') in _bibliographic_entry while rejecting prose.
3. No-image-decode flags on get_text('dict') across references, frontmatter, publication, and graphics.
"""
from __future__ import annotations

import fitz

from linguafloat.document_references import (
    AUTHOR,
    _bibliographic_entry,
    _digital_lines,
    _numbered_citation_evidence,
    _reference_continues,
)


def test_author_regex_supports_hyphenated_initials():
    """East-Asian hyphenated initials must match AUTHOR in both initial-first and surname-first styles."""
    for sample in (
        "C.-W. Chen, S. Chikara, V. S. Zapf, and E. Morosan, Phys. Rev. B 94, 054406 (2016).",
        "Q.-Q. Feng, J.-J. Guo, and G.-H. Guo, Frontiers in Physics 12, 1371171 (2024).",
        "Chen, C.-W., S. Chikara, and E. Morosan, Phys. Rev. B 94, 054406 (2016).",
        "J.-F. L. Smith, Nature 600, 123 (2021).",
    ):
        assert AUTHOR.match(sample), f"AUTHOR failed to match {sample!r}"
        assert _bibliographic_entry(sample), f"_bibliographic_entry failed on {sample!r}"


def test_bibliographic_entry_supports_scholarly_see_leadin_and_rejects_prose():
    """PRL-style 'See, e.g.,' citations must pass while ordinary prose starting with 'See' must fail."""
    for cite in (
        "See, e.g., J. N. Chazalviel, Phys. Rev. B 11, 3918 (1975); J. Hirsch, Phys. Rev. Lett. 83, 1834 (1999).",
        "See also A. B. Smith, Nature 500, 100 (2013).",
        "For a review, see E. Fawcett, Rev. Mod. Phys. 60, 209 (1988).",
        "For recent reviews, see C.-W. Chen et al., Phys. Rev. B 94, 054406 (2016).",
    ):
        assert _bibliographic_entry(cite), f"Missed scholarly citation {cite!r}"

    for prose in (
        "See also Fig. 2 for details of the experimental apparatus.",
        "See Section III for a derivation of the susceptibility tensor.",
        "For a review, see the discussion in the supplementary material.",
        "See, e.g., the temperature dependence plotted in panel (b).",
    ):
        assert not _bibliographic_entry(prose), f"False positive on prose {prose!r}"


def test_numbered_continuation_with_hyphenated_initial_second_entry():
    """A continuation page whose 2nd entry starts with hyphenated initials (e.g. [60] C.-W. Chen) must confirm."""
    rows = [
        {"text": "[59] M. P. Erodici and D. K. Bediako, J. Phys. Chem. C 127, 9787 (2023).", "box": [72, 100, 500, 112], "horizontal": True, "size": 10.0},
        {"text": "[60] C.-W. Chen, S. Chikara, and E. Morosan, Phys. Rev. B 94, 054406 (2016).", "box": [72, 125, 500, 137], "horizontal": True, "size": 10.0},
        {"text": "[61] N. Nosova and N. Baranov, Physica B 673, 415492 (2024).", "box": [72, 150, 500, 162], "horizontal": True, "size": 10.0},
    ]
    assert _numbered_citation_evidence([r["text"] for r in rows], count=2)
    assert _reference_continues(rows, last_number=58, split=None, author_year=False)


def test_digital_lines_accepts_reused_textpage():
    """_digital_lines(page, textpage=tp) must match _digital_lines(page) identically."""
    with fitz.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_text((72, 100), "[1] C.-W. Chen, Phys. Rev. B 94, 054406 (2016).", fontsize=10)
        page.insert_text((72, 120), "[2] See, e.g., J. Hirsch, Phys. Rev. Lett. 83, 1834 (1999).", fontsize=10)
        tp = page.get_textpage(flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)
        direct = _digital_lines(page)
        reused = _digital_lines(page, textpage=tp)
        assert direct == reused
