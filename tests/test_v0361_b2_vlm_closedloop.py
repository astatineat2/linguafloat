"""Exercise block selection, transcription and native fallback without network access."""
from copy import deepcopy
import json
from unittest.mock import Mock

import pymupdf as fitz
import pytest

from linguafloat import document_scan_vlm as vlm
from linguafloat.document_scan_ir import InlineMathCrop, ScanBlock, ScanPageIR


BOX = (20, 30, 360, 70)
PROVIDER = {"base_url": "https://example.invalid/v1", "model": "vision"}


def paragraph(text, **evidence):
    return ScanBlock("body", 0, 0, 0, "paragraph", BOX, text,
                     evidence={"ocr_mean_confidence": .90, **evidence})


def transcript(text, *symbols):
    return dict(source_text=text, verified_symbols=list(symbols), has_legend_markers=False)


def extract(blocks, *responses, lines=()):
    base = Mock()
    base.extract_page.return_value = ScanPageIR(0, 400, 200, blocks=blocks)
    client = Mock(side_effect=[{"choices": [{"message": {"content": raw}, "finish_reason": reason}]}
                               for raw, reason in responses])
    backend = vlm.VlmPerceptionBackend(base, PROVIDER, client=client)
    with fitz.open() as doc:
        page = doc.new_page(width=400, height=200)
        page.insert_text((25, 50), "Measured spin 3/2 at low temperature.")
        result = backend.extract_page(page, lines, [])
    assert client.call_count == len(responses)
    return result.diagnostics


@pytest.mark.parametrize("source,corrected,symbol", [
    ("spin § to determine...", "spin 3/2 to determine...", "3/2"),
    ("powdered -> potd (I td at tic", "powdered Cr metal", "Cr"),
    ("ratio S3/S, of the amplitude", "ratio S_3/S_1 of the amplitude", "S_3/S_1"),
    ("Measurements in 198S at 4.2 K.", "Measurements in 1985 at 4.2 K.", "1985"),
    ("Measurements in l985 at 4.2 K.", "Measurements in 1985 at 4.2 K.", "1985"),
    ("We compare the rendddirinad mode with measured spectra at low temperatures.",
     "We compare the predicted frequencies ω_z for the longitudinal mode with measured spectra at low temperatures.",
     "ω_z"),
], ids=["P61", "P2", "P22", "trailing-letter", "leading-letter", "garbled-word"])
def test_recovered_transcription_reaches_block(source, corrected, symbol):
    block = paragraph(source)
    assert vlm._eligible(block)
    data = transcript(corrected, symbol)
    assert vlm._verify(block, data) == ""
    diagnostics = extract([block], (json.dumps(data), "stop"))
    assert diagnostics["vlm_enhanced"] == 1 and not diagnostics["vlm_fallbacks"]
    assert block.source_text == corrected and not block.inline_maths
    assert block.evidence["perception_source"] == "vlm_enhanced"
    assert block.evidence["vlm_verified_symbols"] == [symbol]


def test_only_eligible_kinds_and_strict_confidence_thresholds():
    clean = [paragraph(text, ocr_min_confidence=.72, ocr_mean_confidence=.85) for text in (
        "Clean prose with three consecutive consonants in strengths.",
        "See § 3.2 for samples in 1985, 3d orbitals, 4.2 K and 0.51%.",
        "The normalized ratio T/T_N, the signal S3/S1, and H2O were measured.",
    )]
    heading = paragraph("spin § to determine...")
    heading.kind = "heading"
    preserved = paragraph("ratio S3/S, of the amplitude", ocr_min_confidence=.2)
    preserved.preserved = True
    blocks = [*clean, heading, preserved]
    before = deepcopy(blocks)
    extract(blocks)
    assert blocks == before
    caption = paragraph("Measured intensities.", ocr_min_confidence=.719)
    caption.kind = "caption"
    assert vlm._eligible(caption)


def test_low_line_uses_only_its_own_blocks_boxes_when_minimum_is_not_reported():
    other = (20, 80, 360, 95)
    lines = [dict(box=list(BOX), text="The spin was measured.", confidence=.69),
             dict(box=list(other), text="No change.", confidence=.99)]
    noisy = paragraph("The spin was measured.", ocr_boxes=[list(BOX)])
    clean = paragraph("No change.", ocr_boxes=[list(other)])
    before = deepcopy(clean)
    corrected = "The spin 3/2 was measured."
    extract([clean, noisy], (json.dumps(transcript(corrected)), "stop"), lines=lines)
    assert noisy.source_text == corrected and clean == before


def test_local_perception_does_not_average_away_one_blurred_line():
    texts = ["The solid samples were prepared in a laboratory",
             "and the spin was measured under nearly constant",
             "conditions with no detectable temperature drift."]
    corrected = " ".join(texts).replace("spin was", "spin 3/2 was")
    client = Mock(return_value=transcript(corrected, "3/2"))
    backend = vlm.VlmPerceptionBackend(provider=PROVIDER, client=client)
    with fitz.open() as doc:
        page = doc.new_page(width=400, height=400)
        lines = []
        for index, text in enumerate(texts):
            baseline = 120 + 13 * index
            page.insert_text((30, baseline), text.replace("spin was", "spin 3/2 was"))
            lines.append(dict(text=text, box=[30, baseline - 10, 350, baseline + 1],
                              confidence=.69 if index == 1 else .99))
        block, = backend.extract_page(page, lines, []).blocks
    assert block.evidence["ocr_mean_confidence"] == pytest.approx(.89)
    assert client.call_count == 1 and block.source_text == corrected


def test_single_damaged_word_is_sufficient_but_unrelated_prose_is_not_accepted():
    block = paragraph("The potd sample was measured under controlled conditions.")
    assert vlm._eligible(block)
    assert not vlm._verify(block, transcript(block.source_text.replace("potd", "powdered")))
    assert vlm._verify(block, transcript("A completely different sentence about autumn leaves.")) == "transcription_drift"


@pytest.mark.parametrize("source,candidate", [
    ("Measured at 4.2 K near spin §.", "Measured at K near spin 3/2."),
    ("Measured at 4.2 K near spin §.", "Measured at 4.3 K near spin 3/2."),
    ("Measured at 4.2 K and 4.2 K.", "Measured at 4.2 K and K."),
    ("Measured in 198S at 198 K.", "Measured in 1985 at K."),
    ("Measured at −0.51% near spin §.", "Measured at 0.51% near spin 3/2."),
])
def test_printed_numbers_are_not_disposable_even_with_noise(source, candidate):
    assert vlm._verify(paragraph(source, ocr_min_confidence=.4), transcript(candidate)) in {
        "numbers_dropped", "numbers_changed"}


def test_unresolved_exception_is_limited_to_the_actual_expression():
    block = paragraph("Measured at 4.2 K with x=7 in this experiment.", unresolved_math=["x=7"])
    assert not vlm._verify(block, transcript("Measured at 4.2 K with x=1 in this experiment."))
    assert vlm._verify(block, transcript("Measured at 4.3 K with x=1 in this experiment."))
    block.evidence["unresolved_math"] = ["4"]
    assert vlm._verify(block, transcript("Measured at 4.3 K with x=7 in this experiment."))


@pytest.mark.parametrize("count,allowed", [(6, True), (7, False), (12, False)])
def test_recovery_has_a_token_budget(count, allowed):
    source = "The measured spin values were compared against the laboratory observations."
    candidate = transcript(source + " 1" * count)
    assert vlm._verify(paragraph(source), candidate)
    assert (vlm._verify(paragraph(source, ocr_min_confidence=.71), candidate) == "") is allowed


def test_chinese_translation_is_rejected_even_if_most_of_the_english_remains():
    block = paragraph("Measured spin § to determine the expected transitions.")
    for text in ("测量自旋", block.source_text + "测量自旋"):
        assert vlm._verify(block, transcript(text)) == "unexpected_translation"
    assert vlm._verify(paragraph("原文 spin 3/2"), transcript("原文自旋 spin 3/2")) == ""


def test_fenced_fraction_does_not_silently_turn_into_a_form_feed():
    raw = r'''```json
{"source_text":"spin \frac{3}{2} to determine...","verified_symbols":["\frac{3}{2}"],"has_legend_markers":false}
```'''
    expected = transcript(r"spin \frac{3}{2} to determine...", r"\frac{3}{2}")
    assert vlm._parse_vlm_json(raw) == expected
    block = paragraph("spin § to determine...")
    extract([block], (raw, "stop"))
    assert block.source_text == expected["source_text"]


def test_cleanup_respects_json_escapes_and_commas_inside_strings():
    raw = r'''Result: {"source_text":"\alpha \mu \delta \frac{3}{2} \\theta \"x\"\n\t\u03b2 ,} ,]",
               "verified_symbols":["\alpha",], "has_legend_markers":false,} End.'''
    assert vlm._parse_vlm_json(raw) == transcript(
        r'\alpha \mu \delta \frac{3}{2} \theta "x"' + '\n\tβ ,} ,]', r'\alpha')
    valid = transcript('A line\nnext\ttext and \\frac{3}{2} with "quotes".')
    assert vlm._parse_vlm_json(json.dumps(valid)) == valid


def test_latex_punctuation_and_commands_beginning_with_u_do_not_break_unicode():
    raw = r'{"source_text":"\(\upsilon\,\%\) \u03bc", "verified_symbols":[], "has_legend_markers":false}'
    assert vlm._parse_vlm_json(raw) == transcript(r"\(\upsilon\,\%\) μ")


def test_only_missing_final_object_delimiter_can_be_inferred():
    data = transcript("Measured spin 3/2.")
    assert vlm._parse_vlm_json(json.dumps(data)[:-1]) == data
    assert vlm._parse_vlm_json("```json\n" + json.dumps(data)[:-1] + "\n```") == data
    assert vlm._parse_vlm_json(json.dumps(data)[:-3]) is None


@pytest.mark.parametrize("raw,reason", [
    ("not JSON", "stop"), ('{"source_text":"interrupted', "stop"),
    ('{"source_text":"missing fields"}', "stop"),
    (json.dumps([transcript("Measured T at equilibrium.")]), "stop"),
    (json.dumps(transcript("Measured T at equilibrium.")) * 2, "stop"),
    (json.dumps(transcript("Measured T at equilibrium.")), "length"),
])
def test_bad_or_incomplete_response_keeps_native_crop_and_allows_next_block(raw, reason):
    block = paragraph("Measured [MATH_001] at equilibrium.", ocr_mean_confidence=.7)
    block.inline_maths = [InlineMathCrop("[MATH_001]", BOX, 8, 8, 0, b"native", "T")]
    before = deepcopy(block)
    next_block = paragraph("The spin § was measured.")
    good = json.dumps(transcript("The spin 3/2 was measured."))
    diagnostics = extract([block, next_block], (raw, reason), (good, "stop"))
    assert diagnostics["vlm_fallbacks"] == diagnostics["vlm_enhanced"] == 1
    assert block.evidence.pop("vlm_fallback_reason") and block == before
    assert next_block.source_text == "The spin 3/2 was measured."
