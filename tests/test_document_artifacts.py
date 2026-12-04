import json
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

from linguafloat.document_artifacts import LayoutSnapshot
from linguafloat.document_core import DocumentJob


def fixture(tmp_path):
    from babeldoc.format.pdf.document_il import Document, Page, PdfCurve, GraphicState
    source = tmp_path / "source.pdf"
    source.write_bytes(b"unchanged-original")
    job = DocumentJob(str(source), str(tmp_path), dict(id="one", model="test", base_url="https://example.invalid", api_mode="responses"))
    work = tmp_path / "work"
    work.mkdir()
    (work / "input.pdf").write_bytes(b"normalized-pdf-with-fonts")
    config = SimpleNamespace(get_working_file_path=lambda name: work / name)
    curve = PdfCurve(ctm=[1.0, 0.0, 0.0, 1.0, 22.5, 30.0],
                     graphic_state=GraphicState(passthrough_per_char_instruction="q 0 G"))
    docs = Document(page=[Page(page_number=0, pdf_curve=[curve])])
    return job, config, docs


def test_snapshot_preserves_pdf_numbers_resources_and_scope(tmp_path):
    job, config, docs = fixture(tmp_path)
    cache = LayoutSnapshot(tmp_path, job, [0])
    assert cache.save(docs, config, {0: [0, 0, 600, 800]})
    restored, pdf, boxes = cache.load(config)
    assert restored == docs
    assert type(restored.page[0].pdf_curve[0].ctm[0]) is float
    assert pdf.read_bytes() == b"normalized-pdf-with-fonts"
    assert boxes == {0: [0, 0, 600, 800]}
    assert LayoutSnapshot(tmp_path, job, [1]).load(config) is None
    job.provider["output_token_limit"] = 4096
    assert LayoutSnapshot(tmp_path, job, [0]).load(config) is None
    job.provider.pop("output_token_limit")
    assert LayoutSnapshot(tmp_path, job, [0]).key == cache.key
    job.provider = {**job.provider, "model": "another-model"}
    assert LayoutSnapshot(tmp_path, job, [0]).load(config) is None
    Path(job.source).write_bytes(b"edited-original")
    assert LayoutSnapshot(tmp_path, job, [0]).load(config) is None


def test_snapshot_corruption_falls_back_without_overwriting_input(tmp_path):
    job, config, docs = fixture(tmp_path)
    cache = LayoutSnapshot(tmp_path, job, [0])
    cache.save(docs, config, {})
    with ZipFile(cache.path) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    entries["translated.json"] = b"corrupt"
    with ZipFile(cache.path, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    assert cache.load(config) is None
    assert Path(job.source).read_bytes() == b"unchanged-original"
    cache.path.write_bytes(b"not-a-zip")
    assert cache.load(config) is None


def test_snapshot_requires_quantity_check_and_keeps_review_on_reload(tmp_path):
    job, config, docs = fixture(tmp_path)
    cache = LayoutSnapshot(tmp_path, job, [0]); cache.quantity_reviews = ['第 1 页：单位待核验']
    assert cache.save(docs, config, {})
    fresh = LayoutSnapshot(tmp_path, job, [0]); assert fresh.load(config)
    assert fresh.quantity_reviews == cache.quantity_reviews
    with ZipFile(cache.path) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(entries['manifest.json']); del manifest['quantity_validation']
    entries['manifest.json'] = json.dumps(manifest)
    with ZipFile(cache.path,'w') as archive:
        for name,data in entries.items(): archive.writestr(name,data)
    assert fresh.load(config) is None


def test_snapshot_restores_both_source_and_completed_graphic_context(tmp_path):
    job, config, docs = fixture(tmp_path)
    cache = LayoutSnapshot(tmp_path, job, [0])
    cache.source_context = [dict(text="magnetic resonance (MR)", role="body", section="Methods")]
    cache.graphic_context = [dict(page=0, source="magnetic resonance (MR)", translation="磁共振（MR）", role="body")]
    assert cache.save(docs, config, {})
    fresh = LayoutSnapshot(tmp_path, job, [0])
    assert fresh.load(config) is not None
    assert fresh.source_context == cache.source_context
    assert fresh.graphic_context == cache.graphic_context


def test_partial_review_checkpoint_is_private_and_preserves_failed_regions(tmp_path):
    from babeldoc.format.pdf.document_il import PdfParagraph
    from linguafloat.document_artifacts import ReviewLayoutCheckpoint
    job, config, docs = fixture(tmp_path)
    good, failed = PdfParagraph(unicode='accepted'), PdfParagraph(unicode='')
    docs.page[0].pdf_paragraph = [good, failed]
    cache = LayoutSnapshot(tmp_path, job, [0])
    pending = {0: [dict(box=[1, 2, 3, 4], status='untranslated')]}
    policy = SimpleNamespace(failed_paragraphs={id(failed)}, retained_regions=pending, warnings=['untranslated'])
    checkpoint = ReviewLayoutCheckpoint(cache, tmp_path/'task', docs, policy)
    assert checkpoint.snapshot.save(docs, config, {})
    assert cache.load(config) is None
    cache.folder.mkdir()
    cache.path.write_bytes(checkpoint.snapshot.path.read_bytes())
    assert cache.load(config) is None
    assert checkpoint.load(LayoutSnapshot(tmp_path, job, [0], 'different'), config) is None
    restored, _, _ = checkpoint.load(cache, config)
    replay = SimpleNamespace(failed_paragraphs=set(), retained_regions={}, warnings=[])
    checkpoint.restore_policy(restored, replay)
    assert replay.failed_paragraphs == {id(restored.page[0].pdf_paragraph[1])}
    assert restored.page[0].pdf_paragraph[0].unicode == 'accepted'
    assert replay.retained_regions == pending and replay.warnings == ['untranslated']
    replay.retained_regions[0][0]['status'] = 'changed'
    replay.retained_regions.clear()
    checkpoint.restore_policy(restored, replay)
    assert replay.retained_regions == pending


def test_snapshot_decoder_preserves_legacy_boolean_and_untyped_numbers():
    from babeldoc.format.pdf.document_il.il_version_1 import PdfFont, PdfCurve
    from linguafloat.document_artifacts import _decoder
    font = _decoder(PdfFont)({"bold": 0, "italic": 1, "serif": "true"})
    assert font.bold is False and font.italic is True and font.serif is True
    curve = _decoder(PdfCurve)({"ctm": [1, 0.0, 22.5], "debug_info": "a"})
    assert curve.ctm == [1, 0.0, 22.5]
    assert type(curve.ctm[0]) is int
    assert curve.debug_info == "a"
