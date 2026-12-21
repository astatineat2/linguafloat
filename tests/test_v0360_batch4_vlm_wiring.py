"""Batch 4. Exercise real PDF assembly and UI snapshots without network access."""
from base64 import b64decode
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
import json
import os
from types import SimpleNamespace as NS
from unittest.mock import Mock

import httpx
import pymupdf as fitz
import pytest

from linguafloat import document_scan_layout as scan
from linguafloat.document_core import DocumentError, DocumentJob, JobControl, JobStore
from linguafloat.document_scan_ir import InlineMathCrop, ScanBlock, ScanPageIR, render_opaque_crop


PROVIDER = dict(base_url="https://example.invalid/v1/chat/completions/", model="vision",
                api_mode="chat_completions")
BOX = (30, 42, 250, 65)
TRANSCRIPT = "FIG. 11. Measured ○ and ● at T/T_N for 3d^4 4s^2 near 4.2 K."


@pytest.fixture
def page():
    with fitz.open() as doc:
        p = doc.new_page(width=300, height=230)
        p.insert_text((30, 60), "FIG. 11. Measured intensities near 4.2 K.")
        yield p


def caption():
    crops = [InlineMathCrop(f"[MATH_{i:03}]", BOX, 8, 8, 0, b"native", raw)
             for i, raw in enumerate(("○", "●", "T/TN", "3d⁴ 4s²"), 1)]
    return ScanBlock("cap", 0, 0, 0, "caption", BOX,
                     "FIG. 11. Measured [MATH_001] and [MATH_002] at [MATH_003] "
                     "for [MATH_004] near 4.2 K.", inline_maths=crops)


def backend_for(blocks, client, **kw):
    from linguafloat.document_scan_vlm import VlmPerceptionBackend
    ir = ScanPageIR(0, 300, 230, blocks=blocks)
    base = NS(extract_page=Mock(return_value=ir))
    return VlmPerceptionBackend(base, provider=kw.pop("provider", PROVIDER), client=client, **kw), ir


def completion(text=TRANSCRIPT, **overrides):
    data = dict(source_text=text, verified_symbols=["○", "●", "T/T_N"], has_legend_markers=True)
    data.update(overrides)
    return {"choices": [{"message": {"content": json.dumps(data)}}]}


@pytest.mark.parametrize("enabled,provider,mock", [
    (False, PROVIDER, True), (True, {}, True), (True, dict(PROVIDER, model=""), True),
    (True, dict(PROVIDER, base_url=""), True), (True, PROVIDER, False),
])
def test_disabled_never_crops_or_sends(page, enabled, provider, mock, monkeypatch):
    send = Mock(side_effect=AssertionError("network"))
    monkeypatch.setattr(httpx, "post", send)
    backend, ir = backend_for([caption()], send if mock else None, enabled=enabled, provider=provider)
    before = deepcopy(ir.blocks)
    assert backend.extract_page(page, [], []) is ir
    assert ir.diagnostics["vlm_status"] == "disabled" and ir.blocks == before
    send.assert_not_called()


def test_dense_caption_uses_only_padded_rgb_crop_and_forwards_base_inputs(page):
    client = Mock(return_value=completion())
    block = caption()
    others = [replace(caption(), kind="heading"), replace(caption(), preserved=True),
              ScanBlock("p", 0, 0, 3, "paragraph", BOX, "Normal text.",
                        evidence={"ocr_mean_confidence": .85})]
    before = deepcopy(others)
    backend, ir = backend_for([block, *others], client, timeout=42)
    backend.extract_page(page, [1], [2], page_number=4, reference_boxes=[BOX], mfd_detector=id)
    backend.base.extract_page.assert_called_once_with(
        page, [1], [2], page_number=4, reference_boxes=[BOX], mfd_detector=id)
    assert client.call_count == 1 and ir.blocks[1:] == before
    args, kwargs = client.call_args
    assert args == ("https://example.invalid/v1/chat/completions",)
    assert kwargs["timeout"] == 42 and kwargs["json"]["model"] == "vision"
    prompt, image = kwargs["json"]["messages"][-1]["content"]
    assert prompt["type"] == "text" and "source_text" in prompt["text"]
    assert image["type"] == "image_url"
    prefix, data = image["image_url"]["url"].split(",")
    assert prefix == "data:image/png;base64"
    assert b64decode(data) == render_opaque_crop(page, BOX, dpi=300, pad_pt=2)
    assert block.source_text == TRANSCRIPT and not block.inline_maths
    assert block.evidence["perception_source"] == "vlm_enhanced"
    assert block.evidence["vlm_verified_symbols"] == ["○", "●", "T/T_N"]


@pytest.mark.parametrize("evidence", [{"unresolved_math": ["T"]}, {"ocr_mean_confidence": .84}])
def test_paragraph_eligibility(page, evidence):
    block = ScanBlock("p", 0, 0, 0, "paragraph", BOX, "Temperature T/TN.", evidence=evidence)
    backend, _ = backend_for([block], Mock(return_value=completion(
        "Temperature T/T_N.", verified_symbols=["T/T_N"], has_legend_markers=False)))
    backend.extract_page(page, [], [])
    assert block.source_text == "Temperature T/T_N."


@pytest.mark.parametrize("status", [400, 404, 422])
def test_unsupported_vision_stops_for_remaining_blocks_and_pages(page, status):
    response = httpx.Response(status, json={"error": {"message": "Image input is not supported"}})
    client = Mock(return_value=response)
    blocks = [caption(), caption()]
    before = deepcopy(blocks)
    backend, _ = backend_for(blocks, client)
    for _ in range(2):
        backend.extract_page(page, [], [])
    assert client.call_count == 1 and backend._vision_unsupported
    for block, original in zip(blocks, before):
        assert block.evidence.pop("vlm_fallback_reason")
        assert block == original


@pytest.mark.parametrize("bad", [
    completion(""), completion("FIG. 11."), completion(TRANSCRIPT * 8),
    completion(TRANSCRIPT.replace("FIG. ", "")), completion(TRANSCRIPT.replace("○", "")),
    completion(TRANSCRIPT.replace("4.2", "4.3")), completion(TRANSCRIPT.replace("3d^4", "3d^5")),
    completion(TRANSCRIPT.replace("T/T_N", "[MATH_003]")),
    completion(TRANSCRIPT.replace("T/T_N", "［MATH 003］")),
    completion(TRANSCRIPT.replace("T/T_N", "")), completion(verified_symbols="○"),
    completion(has_legend_markers="true"), {"choices": [{"message": {"content": "not JSON"}}]},
    httpx.Response(503, text="private"), httpx.ReadTimeout("private"),
])
def test_rejected_response_keeps_exact_native_crops(page, bad):
    block = caption()
    original = deepcopy(block)
    client = Mock(side_effect=bad) if isinstance(bad, Exception) else Mock(return_value=bad)
    backend, _ = backend_for([block], client)
    backend.extract_page(page, [], [])
    reason = block.evidence.pop("vlm_fallback_reason")
    assert reason and "private" not in reason and block == original
    assert not backend._vision_unsupported


def test_roman_table_number_is_bound_to_its_label(page):
    block = caption()
    block.source_text = block.source_text.replace("FIG. 11", "TABLE VII")
    backend, _ = backend_for([block], Mock(return_value=completion(TRANSCRIPT.replace("FIG. 11", "TABLE VI"))))
    backend.extract_page(page, [], [])
    assert block.source_text.startswith("TABLE VII") and block.inline_maths
    assert block.evidence["vlm_fallback_reason"]


def test_job_settings_and_metadata(tmp_path):
    source = tmp_path / "paper.pdf"
    source.touch()
    job = DocumentJob(str(source), str(tmp_path), PROVIDER, job_id="batch4")
    assert job.scan_mode == "reflow" and job.scan_vlm_assist is False
    job.validate()
    job = replace(job, scan_mode="inplace", scan_vlm_assist=True)
    job.validate()
    with closing(JobStore(tmp_path / "jobs.db")) as store:
        store.status(job, "running")
        config = json.loads(store.recent()[0][2])["configuration"]
        assert config["scan_mode"] == "inplace" and config["scan_vlm_assist"] is True
    with pytest.raises(DocumentError, match="扫描件排版模式无效。"):
        replace(job, scan_mode="auto").validate()
    for invalid in (1, "false", None):
        with pytest.raises(DocumentError, match="扫描公式视觉增强设置无效。"):
            replace(job, scan_vlm_assist=invalid).validate()
    pytest.importorskip("keyring")
    from linguafloat.config import AppSettings, ConfigStore
    config = ConfigStore(tmp_path / "config.json")
    config.save(AppSettings(document_scan_mode="inplace", document_scan_vlm_assist=True))
    loaded = config.load()
    assert loaded.document_scan_mode == "inplace" and loaded.document_scan_vlm_assist is True
    config.path.write_text('{"document_scan_mode":[],"document_scan_vlm_assist":1}')
    loaded = config.load()
    assert loaded.document_scan_mode == "reflow" and loaded.document_scan_vlm_assist is False


def paper(tmp_path, count=1, **options):
    path = tmp_path / "paper.pdf"
    with fitz.open() as doc:
        for i in range(count):
            doc.new_page(width=300, height=230).insert_text((30, 60), f"Original panel {i+1}")
        doc.save(path)
    job = DocumentJob(str(path), str(tmp_path), PROVIDER.copy(), job_id="scan", pdf_mode="layout",
                      workflow="body", **options)
    raw = json.dumps(dict(lines=[dict(text="Source text.", box=[30, 48, 120, 60])], areas=[]))
    return NS(job=job, control=JobControl(), store=NS(get=lambda key: raw), translate=lambda _: "正文译文。" * 60)


def assemble(tmp_path, translator, kinds):
    paths, _ = scan.translate_mixed_layout_pdf(translator.job, translator, tmp_path, lambda _: None,
                                               list(range(len(kinds))), dict(enumerate(kinds)))
    report = json.loads((tmp_path / "layout-report.json").read_text("utf8"))
    spans = json.loads((tmp_path / ".graphics-source/manifest.json").read_text("utf8"))["pages"]
    return paths, report, spans


@pytest.mark.parametrize("mixed", [False, True])
def test_real_reflow_continuations_and_following_pages(tmp_path, monkeypatch, mixed):
    t = paper(tmp_path, 3 if mixed else 1, skip_references=True,
              reference_boundary={"page_boxes": {}, "whole_pages": [1] if mixed else []})
    enhanced = []
    monkeypatch.setattr("linguafloat.document_graphics.DocumentEnhancer.apply",
                        lambda self, src, dst: enhanced.append((src.number, dst.number)))
    monkeypatch.setattr("linguafloat.document_failures.mark_pdf", lambda *a, **kw: pytest.fail("legacy marks"))

    def digital(job, owner, folder, emit, *, defer_graphics):
        assert job.pages == "3" and defer_graphics and owner is t
        path = folder / "digital.pdf"
        with fitz.open() as doc:
            doc.new_page(width=300, height=230).insert_text((30, 60), "Digital translation")
            doc.save(path)
        (folder / "layout-report.json").write_text("{}")
        return [str(path)], []

    monkeypatch.setattr("linguafloat.document_pdf._translate_layout_pdf", digital)
    kinds = ["scan_image"] + (["scan_ocr", "digital"] if mixed else [])
    paths, report, spans = assemble(tmp_path, t, kinds)
    assert report["scan_mode"] == "reflow" and report["scan_vlm_assist"] is False
    assert report["continuations"] == {"1": 2}
    expected = [dict(source=0, start=0, count=2, selected=True)]
    if mixed:
        expected += [dict(source=1, start=2, count=1, selected=False),
                     dict(source=2, start=3, count=1, selected=True)]
    assert spans == expected and enhanced == ([(2, 3)] if mixed else [])
    with fitz.open(paths[0]) as mono, fitz.open(paths[1]) as dual:
        assert len(mono) == len(dual) == (4 if mixed else 2)
        assert "第1页（续2）" in "".join(mono[1].get_text().split())
        body = fitz.Rect(0, 26, 300, 230)
        assert "".join("".join(p.get_text(clip=body).split()) for p in (mono[0], mono[1])) == "正文译文。" * 60
        for i in range(2):
            assert f"Original 1 | Translation {i+1}/2" in dual[i].get_text()
            assert "Original panel 1" in dual[i].get_text()
            assert dual[i].get_text(clip=fitz.Rect(320, 26, 620, 256)).split() == mono[i].get_text().split()
        if mixed:
            assert "Original panel 2" in mono[2].get_text()
            assert "Digital translation" in mono[3].get_text() and "Digital translation" in dual[3].get_text()


def test_inplace_uses_original_overlay_and_enhancement(tmp_path, monkeypatch):
    from test_document_strict_layout import scan_fixture
    t = paper(tmp_path, scan_mode="inplace", scan_vlm_assist=True)
    path, region = scan_fixture(tmp_path)
    t.job.source = str(path)
    t.translate = lambda _: "译文示例。"
    monkeypatch.setattr(scan.ScanAnalyzer, "regions", lambda *a: [region])
    calls = []
    monkeypatch.setattr("linguafloat.document_failures.mark_pdf", lambda *a, **kw: calls.append("mark"))
    monkeypatch.setattr("linguafloat.document_graphics.DocumentEnhancer.apply", lambda *a: calls.append("apply"))
    paths, report, spans = assemble(tmp_path, t, ["scan_ocr"])
    assert calls == ["mark", "apply"] and report["scan_mode"] == "inplace"
    assert report["scan_vlm_assist"] is True and not report["continuations"]
    assert spans == [dict(source=0, start=0, count=1, selected=True)]
    with fitz.open(paths[0]) as mono, fitz.open(path) as before:
        assert len(mono) == 1 and "译文示例" in mono[0].get_text().replace(" ", "")
        clip = fitz.Rect(0, 85, 300, 180)
        assert mono[0].get_pixmap(clip=clip).samples == before[0].get_pixmap(clip=clip).samples


@pytest.mark.parametrize("mode,width", [("reflow", 301), ("inplace", 300)])
def test_fragment_size_guard_checks_every_page(tmp_path, monkeypatch, mode, width):
    t = paper(tmp_path, scan_mode=mode)
    fragment = fitz.open()
    fragment.new_page(width=300, height=230)
    fragment.new_page(width=width, height=230)
    monkeypatch.setattr(scan, "translate_scan_page", lambda *args: (fragment, [], []))
    with pytest.raises(DocumentError, match="尺寸校验失败"):
        assemble(tmp_path, t, ["scan_image"])
    assert fragment.is_closed


def test_vision_job_secret_is_transient_and_offline_replay_never_sends(tmp_path, monkeypatch):
    t = paper(tmp_path, 2, scan_vlm_assist=True, skip_references=True,
              reference_boundary={"page_boxes": {"0": [[0, 120, 300, 190]]}})
    t._key = "dummy-worker-secret"
    lines = [dict(text="Source text.", box=[30, 48, 120, 60], confidence=.6),
             dict(text="References", box=[30, 150, 120, 160], confidence=.6)]
    t.store.get = lambda _: json.dumps(dict(lines=lines, areas=[]))
    post = Mock(return_value=httpx.Response(422, text="unsupported image input"))
    monkeypatch.setattr(httpx, "post", post)
    sent = []
    t.translate = lambda text: sent.append(text) or "译文"
    with fitz.open(t.job.source) as source:
        analyzer = scan.ScanAnalyzer(t, lambda _: None)
        for n in (0, 1):
            fragment, _, _ = scan.translate_scan_page(source, n, "scan_ocr", analyzer, "digest", t, None)
            fragment.close()
            if n == 0:
                assert sent == ["Source text."]
        assert post.call_count == 1
        assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer dummy-worker-secret"
        assert post.call_args.kwargs["timeout"] == 90 and "api_key" not in t.job.provider
        t.job.relayout_only = True
        fragment, _, _ = scan.translate_scan_page(source, 0, "scan_ocr", scan.ScanAnalyzer(t, None), "digest", t, None)
        fragment.close()
        assert post.call_count == 1


def test_headless_preferences_busy_and_queue(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    pytest.importorskip("keyring")
    from PySide6.QtWidgets import QApplication
    from linguafloat.config import AppSettings
    from linguafloat.document_ui import DocumentController, DocumentPage
    app = QApplication.instance() or QApplication([])
    page = DocumentPage()
    settings = AppSettings(document_output_dir=str(tmp_path))
    controller = DocumentController(page, settings, NS(get_api_key=lambda *a: "dummy"), tmp_path / "ui.db")
    page.set_profiles(settings.providers, settings.active_provider)
    assert page.scan_mode.currentData() == "reflow" and not page.scan_vlm_assist.isChecked()
    changes = []
    page.preferences_changed.connect(changes.append)
    page.scan_vlm_assist.setChecked(True)
    page.scan_mode.setCurrentIndex(page.scan_mode.findData("inplace"))
    assert changes[-1]["document_scan_mode"] == "inplace" and not page.scan_vlm_assist.isEnabled()
    assert settings.document_scan_mode == "inplace" and settings.document_scan_vlm_assist
    page.apply_settings(AppSettings(**page.preferences()))
    page.scan_mode.setCurrentIndex(page.scan_mode.findData("reflow"))
    assert page.scan_vlm_assist.isChecked() and page.scan_vlm_assist.isEnabled()
    page.pdf_mode.setCurrentIndex(page.pdf_mode.findData("reading"))
    assert not page.scan_mode.isEnabled() and not page.scan_vlm_assist.isEnabled()
    page.pdf_mode.setCurrentIndex(page.pdf_mode.findData("layout"))
    source = tmp_path / "ui.pdf"
    source.touch()
    page.add_files([str(source)])
    page.review.images.setChecked(False)
    monkeypatch.setattr("linguafloat.document_ui.worker_command", lambda: (source, source))
    monkeypatch.setattr(controller, "next_job", lambda: None)
    controller.start()
    assert len(controller.queue) == 1, page.status.text()
    job, _, _ = controller.queue[0]
    assert job.scan_mode == "reflow" and job.scan_vlm_assist is True
    assert not page.scan_mode.isEnabled() and not page.scan_vlm_assist.isEnabled()
    page.close()
    app.processEvents()
