import json

import pymupdf as fitz
import pytest

from linguafloat.document_core import JobControl
from linguafloat.document_pdf import translate_reading_pdf
from linguafloat.document_references import pdf_boundary, reference_boxes, reference_page_only
from test_document_core import job_for
from test_document_formats import FakeTranslator


def fixed_start(monkeypatch, **values):
    import linguafloat.document_references as references
    start = dict(page=0, y=90, boxes=[[0, 90, 600, 800]], title="References",
                 scanned=False, column="full", uncertain_pages=[])
    start.update(values)
    monkeypatch.setattr(references, "_pdf_start", lambda *args: dict(start))


def test_numbered_references_continue_at_top_of_other_column():
    with fitz.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_text((45, 82), 'ORCID iDs')
        page.insert_text((45, 160), 'References', fontname='hebo')
        for start, x, y in [(1, 48, 185), (4, 315, 82)]:
            for n in range(start, start + 3):
                row = y + 24 * (n - start)
                page.insert_text((x, row), f'[{n}] Smith A and Jones B 2023 J. Phys. 35 405603', fontsize=9)
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        assert len(reference_boxes(boundary, 0)) == 2
        for text in ('[1]', '[4]', '[6]'):
            assert any(fitz.Rect(b).intersects(page.search_for(text)[0]) for b in reference_boxes(boundary, 0))
        assert not any(fitz.Rect(b).intersects(page.search_for('ORCID iDs')[0])
                       for b in reference_boxes(boundary, 0))


def test_continuation_uses_the_actual_gutter_not_a_fixed_fraction():
    with fitz.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_text((40, 130), 'References', fontname='hebo')
        page.insert_text((40, 55), 'Earlier body must stay translatable.')
        for start, x, y in [(1, 44, 150), (4, 306, 72)]:
            for n in range(start, start + 3):
                page.insert_text((x, y + 21 * (n - start)),
                                 f'{n}. Cole,A. and Huang,F. (2018) A title. J. Testing, 42, 190-195.', fontsize=8)
        doc.new_page(width=600, height=800).insert_text((40, 60), 'Appendix')
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        page = doc[0]
        areas = [fitz.Rect(b) for b in reference_boxes(boundary, 0)]
        assert len(areas) == 2
        assert any(b.contains(page.search_for('4. Cole')[0]) for b in areas)
        assert not any(b.intersects(page.search_for('Earlier body')[0]) for b in areas)


@pytest.mark.parametrize('shifted_media', [False, True])
def test_cropped_tail_preserves_print_and_links_in_page_local_coordinates(shifted_media):
    from linguafloat.document_references import retain_pdf_tail
    with fitz.open() as source, fitz.open() as target:
        raw = source.new_page(width=620, height=800)
        if shifted_media:
            raw.set_mediabox(fitz.Rect(9, 9, 609, 809))
        else:
            raw.set_cropbox(fitz.Rect(9, 0, 609, 800))
        raw.insert_text((40, 115), 'References', fontname='hebo')
        for n in (1, 2):
            raw.insert_text((40, 120 + n * 21), f'{n}. Cole A, Lee B. Title. Cell. 2021;5:312.', fontsize=9)
        raw.insert_link({'kind': fitz.LINK_URI, 'from': raw.search_for('Title')[0], 'uri': 'https://example.org/paper'})
        raw = source.reload_page(raw)
        boundary = pdf_boundary(source, JobControl(), lambda _: None)
        box = fitz.Rect(reference_boxes(boundary, 0)[0])
        assert boundary['pdf_boxes']['0'][0][0] == 9
        rendered = target.new_page(width=600, height=800)
        rendered.insert_text((40, 72), 'Neighboring translation')
        rendered.insert_text((40, 140), 'Stale translated citation')
        retain_pdf_tail(rendered, raw, dict(boxes=[box]))
        assert 'Neighboring translation' in rendered.get_text()
        assert rendered.get_textbox(box).split() == raw.get_textbox(box).split()
        assert rendered.get_pixmap(clip=box).samples == raw.get_pixmap(clip=box).samples
        assert target.reload_page(rendered).get_links()[0]['uri'] == 'https://example.org/paper'


def test_wrapped_citation_keyword_does_not_end_bibliography(monkeypatch):
    fixed_start(monkeypatch)
    with fitz.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_text((40, 105), "References")
        page.insert_text((40, 135), "[1] Smith, A long article title")
        page.insert_text((40, 150), "Supplementary methods in scientific research.")
        page.insert_text((40, 180), "[2] Jones, Another article.")
        page.insert_text((40, 250), "Appendix A", fontsize=14)
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        assert boundary["end"]["y"] > 220
        assert any(fitz.Rect(b).contains(page.search_for("Supplementary methods")[0])
                   for b in reference_boxes(boundary, 0))


def test_wrapped_page_number_is_not_a_new_entry_or_body_boundary(monkeypatch):
    fixed_start(monkeypatch)
    with fitz.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_text((40, 105), 'References')
        for x, y, text in [(40, 135, '1. Hall J, Lee B. Title. Cell. 2021;5:312.'),
                           (40, 153, '2. Dawn A. A long title.'),
                           (53, 165, 'Methods in biology. Cell. 2021;5:312-'),
                           (53, 177, '328. [PubMed: 11223344]'),
                           (40, 195, '3. Hill J. Short title. Cell. 2021;5:321. Epub ahead of print.'),
                           (40, 245, '4. Compare the unlabelled results in this section.')]:
            page.insert_text((x,y), text, fontsize=9)
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        box = fitz.Rect(reference_boxes(boundary, 0)[0])
        assert box.contains(page.search_for('328. [PubMed: 11223344]')[0])
        assert box.contains(page.search_for('Short title')[0])
        assert not box.intersects(page.search_for('Compare the unlabelled results')[0])


def test_inline_following_section_stops_at_a_styled_flush_label(monkeypatch):
    fixed_start(monkeypatch)
    with fitz.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_text((40, 105), 'References')
        page.insert_text((40, 135), '1. Hall J, Lee B. Title. Cell. 2021;5:312.', fontsize=9)
        page.insert_text((40, 155), '2. Hill J. A paper about methods.', fontsize=9)
        page.insert_text((52, 167), 'Methods', fontname='hebo', fontsize=9)
        page.insert_text((90, 167), 'in other disciplines. Cell. 2021;5:321.', fontsize=9)
        page.insert_text((40, 181), 'Acknowledgements', fontname='hebo', fontsize=9)
        page.insert_text((122, 181), ' We thank the reviewers.', fontsize=9)
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        box = fitz.Rect(reference_boxes(boundary, 0)[0])
        assert box.contains(page.search_for('Methods')[0])
        assert not box.intersects(page.search_for('Acknowledgements')[0])


def test_last_citation_is_completed_by_a_hanging_publication_on_next_page(monkeypatch):
    fixed_start(monkeypatch)
    with fitz.open() as doc:
        a = doc.new_page(width=600, height=800)
        a.insert_text((40, 105), 'References')
        a.insert_text((40, 660), '1. Hall J, Lee B. Title. Cell. 2021;5:312.', fontsize=9)
        a.insert_text((40, 730), '2. Hill J. 2021. A very long title', fontsize=9)
        a.insert_text((53, 742), 'wrapping onto the next page', fontsize=9)
        b = doc.new_page(width=600, height=800)
        b.insert_text((53, 60), 'of the journal. Cell 5:312-320.', fontsize=9)
        b.insert_text((40, 78), '3. Hall J, Lee B. Title. Cell. 2021;5:312.', fontsize=9)
        b.insert_text((40, 98), '4. Hall J, Lee B. Title. Cell. 2021;5:313.', fontsize=9)
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        assert fitz.Rect(reference_boxes(boundary, 0)[0]).contains(doc[0].search_for('wrapping onto')[0])
        assert reference_page_only(boundary, 1)
        b.insert_text((40, 48), 'Appendix A', fontname='hebo', fontsize=10)
        separated = pdf_boundary(doc, JobControl(), lambda _: None)
        assert not reference_page_only(separated, 1)


def test_unconfirmed_following_pages_are_not_all_references(monkeypatch):
    fixed_start(monkeypatch)
    with fitz.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_text((40, 105), "References")
        page.insert_text((40, 135), "[1] First article")
        page.insert_text((40, 165), "[2] Second article")
        doc.new_page(width=600, height=800).insert_text((40, 100), "Experimental details and more body text.")
        doc.new_page(width=600, height=800).insert_text((40, 100), "Further results.")
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        assert not reference_boxes(boundary, 1)
        assert not reference_boxes(boundary, 2)
        assert not reference_page_only(boundary, 1)
        assert boundary["uncertain_end"]["page"] == 1


def test_numbered_appendix_heading_ends_bibliography(monkeypatch):
    fixed_start(monkeypatch)
    with fitz.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_text((40, 105), "References")
        page.insert_text((40, 135), "[1] First article")
        page.insert_text((40, 165), "[2] Second article")
        page.insert_text((40, 250), "1. Appendix A", fontsize=14)
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        assert boundary["end"]["page"] == 0
        assert not any(fitz.Rect(b).intersects(page.search_for("Appendix")[0])
                       for b in reference_boxes(boundary, 0))


@pytest.mark.parametrize('layout', ['citations', 'body-list', 'no-end'])
def test_untitled_left_bibliography_has_independent_end_and_right_column(monkeypatch, layout):
    from types import SimpleNamespace
    from babeldoc.docvision.doclayout import OnnxModel
    from linguafloat.document_references import boundary_intersects
    prediction = SimpleNamespace(names={0: 'plain text'}, boxes=[
        SimpleNamespace(cls=0, conf=.98, xyxy=[78, 338, 564, 548])])
    monkeypatch.setattr(OnnxModel, 'from_pretrained',
                        lambda: SimpleNamespace(predict=lambda *a, **k: [prediction]))
    with fitz.open() as doc:
        for _ in range(2):
            page = doc.new_page(width=600, height=800)
            page.insert_text((206, 782), 'Example Publishers. All rights reserved.', fontsize=10)
            page.insert_text((40, 90), 'Ordinary material above the citations.', fontsize=8)
        page = doc[1]
        for y in (100, 140, 180, 220, 260):
            page.insert_text((315, y), 'Independent body in the right column.', fontsize=8)
        for n in range(1, 5):
            y = 180 + 25 * (n - 1)
            text = ("The Coastal SurveyConsortium. A survey of sandstone." if n == 1 else
                    "Beck, E. et al. Sedimentary layers. Geology 15, 1-10 (2018).")
            if layout == 'body-list':
                text = 'Repeat the measurements on another sample.'
            page.insert_text((40, y), f'{n}. {text}', fontsize=8)
            if n == 1:
                page.insert_text((54, y + 9), '10.1234/example (this issue).', fontsize=8)
        if layout != 'no-end':
            page.insert_text((40, 287), 'Supplementary Information', fontname='hebo', fontsize=9)
            page.insert_text((40, 302), 'This is an independent section of prose.', fontsize=8)
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        if layout != 'citations':
            assert boundary is None
            return
        assert boundary and boundary['evidence'] == 'untitled-numbered-citations'
        assert boundary['column'] == boundary['end']['column'] == 'left'
        assert boundary['page_boxes']['1'][0][3] < boundary['end']['y'] - 1.5
        for text in ('SurveyConsortium', '10.1234/example', '4. Beck'):
            assert boundary_intersects(boundary, 1, page.search_for(text)[0])
        for text in ('Ordinary material', 'Independent body', 'Supplementary Information'):
            assert not boundary_intersects(boundary, 1, page.search_for(text)[0])
        assert not any(fitz.Rect(box).intersects(page.search_for('All rights reserved')[0])
                       for box in boundary['page_boxes']['1'])


def test_running_folio_group_does_not_swallow_nearby_prose():
    from linguafloat.document_references import _publisher_boxes
    with fitz.open() as doc:
        page = doc.new_page(width=600, height=800)
        def fragment(text, x, width):
            return dict(text=text, box=(x, 772, x + width, 778), horizontal=True, size=6)
        repeated = [fragment('A P R I L', 325, 24), fragment('J O U R N A L', 418, 32)]
        variable = [fragment('2 0 2 4 | V O L', 353, 37), fragment('1 8 |', 394, 19), fragment('| 1 3', 453, 13)]
        body = fragment('Appendix note', 472, 48)
        boxes = [fitz.Rect(b) for b in _publisher_boxes(page, repeated, [*variable, body])]
        assert all(any(b.contains(fitz.Rect(r['box'])) for b in boxes) for r in variable)
        assert not any(b.intersects(fitz.Rect(body['box'])) for b in boxes)


def test_left_column_appendix_unprotects_entire_following_right_column(monkeypatch):
    fixed_start(monkeypatch, column="both", boxes=[[0, 90, 280, 800], [280, 40, 600, 800]])
    with fitz.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_text((40, 105), "References")
        page.insert_text((40, 135), "[1] First article")
        page.insert_text((40, 165), "[2] Second article")
        page.insert_text((40, 250), "Appendix A", fontsize=14)
        page.insert_text((320, 80), "Appendix continuation in right column")
        page.insert_text((320, 110), "More supporting results")
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        assert boundary["end"]["column"] == "left"
        assert all(box[2] <= 280 for box in reference_boxes(boundary, 0))
        assert not any(fitz.Rect(b).intersects(page.search_for("right column")[0])
                       for b in reference_boxes(boundary, 0))


def test_reading_right_appendix_does_not_move_left_body_after_references(tmp_path, monkeypatch):
    fixed_start(monkeypatch, column="right", boxes=[[240, 90, 600, 800]])
    path = tmp_path / "columns.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_text((30, 400), "LEFT BODY BELOW APPENDIX")
        page.insert_text((250, 105), "References")
        page.insert_text((250, 135), "[1] First article")
        page.insert_text((250, 165), "[2] Second article")
        page.insert_text((250, 250), "Appendix A", fontsize=14)
        page.insert_text((250, 280), "RIGHT APPENDIX BODY")
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        assert boundary["end"]["column"] == "right"
        assert boundary["end"]["split_x"] == 240
        doc.save(path)
    job = job_for(path, skip_references=True)
    job.reference_boundary = boundary
    translator = FakeTranslator(job)
    sent = []
    translate = translator.translate
    def capture(text):
        sent.append(text)
        return translate(text)
    translator.translate = capture
    outputs, _ = translate_reading_pdf(job, translator, tmp_path, lambda _: None)
    assert len(sent) == 2
    assert any("LEFT BODY" in text and "APPENDIX BODY" not in text for text in sent)
    assert any("RIGHT APPENDIX BODY" in text and "LEFT BODY" not in text for text in sent)
    with fitz.open(outputs[0]) as mono:
        assert "LEFT BODY" in mono[0].get_text()
        assert "[1] First article" in mono[1].get_text()
        assert "RIGHT APPENDIX BODY" in mono[2].get_text()


def test_reading_uncertain_reference_page_is_reported_not_silently_skipped(tmp_path):
    path = tmp_path / "uncertain.pdf"
    with fitz.open() as doc:
        doc.new_page(width=600, height=800).insert_text((40, 100), "Body and references overlap")
        doc.save(path)
    job = job_for(path, skip_references=True)
    job.reference_boundary = dict(page=0, boxes=[[0, 0, 600, 800]],
                                  page_boxes={"0": [[0, 0, 600, 800]]}, uncertain_pages=[0])
    translator = FakeTranslator(job)
    translate_reading_pdf(job, translator, tmp_path, lambda _: None)
    assert translator.calls == 0
    report = json.loads((tmp_path / "layout-report.json").read_text(encoding="utf-8"))
    assert report["untranslated_regions"]["0"][0]["stage"] == "参考文献边界"


def test_positioned_ocr_failure_keeps_reading_page_and_continues(tmp_path, monkeypatch):
    from linguafloat.document_pdf import DocumentOcr
    path = tmp_path / "positioned-ocr.pdf"
    with fitz.open() as doc:
        doc.new_page(width=600, height=800).insert_text((40, 100), "First page")
        doc.new_page(width=600, height=800).insert_text((40, 100), "Second page body")
        doc.save(path)
    monkeypatch.setattr("linguafloat.document_pdf.needs_page_ocr", lambda page, text: page.number == 0)
    def recognize(self, page, positioned=False):
        if positioned:
            raise ValueError("positioned recognition failed")
        return "First page"
    monkeypatch.setattr(DocumentOcr, "recognize", recognize)
    job = job_for(path, skip_references=True)
    job.reference_boundary = dict(page=0, boxes=[[0, 200, 600, 800]],
                                  page_boxes={"0": [[0, 200, 600, 800]]})
    translator = FakeTranslator(job)
    outputs, _ = translate_reading_pdf(job, translator, tmp_path, lambda _: None)
    assert translator.calls == 1
    with fitz.open(outputs[0]) as mono:
        assert "First page" in mono[0].get_text()
        assert "Second page body" in mono[-1].get_text()


def test_worker_retains_uncertain_end_in_final_warnings(tmp_path, monkeypatch):
    from linguafloat.document_core import JobStore
    from linguafloat.document_worker import execute
    fixed_start(monkeypatch)
    path = tmp_path / "uncertain-end.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_text((40, 105), "References")
        page.insert_text((40, 135), "[1] First article")
        page.insert_text((40, 165), "[2] Second article")
        doc.new_page(width=600, height=800).insert_text((40, 100), "Unlabelled supporting body text")
        doc.save(path)
    job = job_for(path, pdf_mode="reading", skip_references=True)
    translator = FakeTranslator(job)
    events = []
    store = JobStore(tmp_path / "worker.sqlite")
    try:
        execute(job, "unused", store, translator.control, events.append, translator)
    finally:
        store.close()
    assert events[-1]["type"] == "finished"
    assert any("原始第 2 页起未确认参考文献续页范围" in warning for warning in events[-1]["warnings"])
