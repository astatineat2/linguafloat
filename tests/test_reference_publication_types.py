from types import SimpleNamespace

import pymupdf as fitz
import pytest

from linguafloat.document_core import JobControl
from linguafloat.document_references import boundary_intersects, pdf_boundary


@pytest.fixture(autouse=True)
def local_layout(monkeypatch):
    from babeldoc.docvision.doclayout import OnnxModel

    prediction = SimpleNamespace(names={}, boxes=[])
    monkeypatch.setattr(OnnxModel, 'from_pretrained',
                        lambda: SimpleNamespace(predict=lambda *a, **kw: [prediction]))


def protected(boundary, page, text):
    return bool(boundary and boundary_intersects(boundary, page.number, page.search_for(text)[0]))


def test_typed_references_with_wrapped_title_and_repeated_author():
    with fitz.open() as doc:
        page = doc.new_page(width=460, height=550)
        page.insert_text((42, 82), 'References', fontsize=15, fontname='hebo')
        page.insert_text((42, 108), '[1] A. Smith, "Sensor calibration," Technical Report')
        page.insert_text((62, 121), 'XR-52, 1989.')
        page.insert_text((42, 142), '[2] B. Jones, "Precision probe," U.S. Patent 2,712,100, 1970.')
        page.insert_text((42, 163), '[3] ---, "Detector circuit," EP Patent 1234567, 1972.')
        page.insert_text((42, 184), '[4] River Research Institute, "Calibration manual," 2012.')
        page.insert_text((62, 197), '[Online]. Available: https://example.org/manual')
        page.insert_text((42, 218), '[5] R. Perez, "Noise analysis," Ph.D. thesis, Ridge University, 2013.')
        page.insert_text((42, 256), "Publisher's Note", fontsize=14, fontname='hebo')
        page.insert_text((42, 279), 'An independent statement about the research.')
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        for text in ('XR-52', 'Precision probe', 'Detector circuit', 'Calibration manual', 'Noise analysis'):
            assert protected(boundary, page, text), text
        assert not protected(boundary, page, 'independent statement')


def test_numbers_and_publication_mentions_instructions_are_not_citations():
    with fitz.open() as doc:
        page = doc.new_page(width=490, height=550)
        page.insert_text((42, 82), 'References', fontsize=15, fontname='hebo')
        page.insert_text((42, 110), '[1] A. Smith tested Technical Report XR-52, 1989 as a filename.')
        page.insert_text((42, 138), '[2] B. Jones tried lookups for US Patent 2,712,100.')
        page.insert_text((42, 166), '[3] See doi:10.1234/example for installation instructions.')
        assert pdf_boundary(doc, JobControl(), lambda _: None) is None


def test_unnumbered_report_and_patent_are_publication_evidence():
    with fitz.open() as doc:
        page = doc.new_page(width=465, height=550)
        page.insert_text((42, 82), 'References', fontsize=15, fontname='hebo')
        page.insert_text((42, 114), 'A. Smith, "Sensor calibration," Technical Report XR-52, 1989.')
        page.insert_text((42, 140), 'B. Jones, "Precision probe," U.S. Patent 2,712,100, 1970.')
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        assert protected(boundary, page, 'XR-52')
        assert protected(boundary, page, 'Precision probe')


def test_centered_page_number_is_not_part_of_last_publication():
    with fitz.open() as doc:
        page = doc.new_page(width=460, height=550)
        page.insert_text((42, 82), 'References', fontsize=15, fontname='hebo')
        page.insert_text((42, 115), '[1] A. Smith, "Sensor calibration," Technical Report XR-52, 1989.')
        page.insert_text((42, 150), '[2] B. Jones, "Precision probe," U.S. Patent 2,712,100, 1970.')
        page.insert_text((42, 190), '[3] A. Doe, "Noise analysis," Ph.D. thesis, Ridge University, 2013.')
        page.insert_text((227, 495), '1', fontsize=10)
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        assert protected(boundary, page, 'Noise analysis')


def test_publisher_heading_in_a_hanging_citation_is_not_an_end():
    with fitz.open() as doc:
        page = doc.new_page(width=450, height=525)
        page.insert_text((42, 82), 'References', fontsize=15, fontname='hebo')
        page.insert_text((42, 121), '[1] A. Smith, Phys. Rev. B 106, 014401 (2022).')
        page.insert_text((42, 150), '[2] B. Jones, Nat. Phys. 19, 84-90 (2023).')
        page.insert_text((63, 163), "Publisher's Note", fontsize=11, fontname='hebo')
        page.insert_text((42, 191), '[3] J. Peters, Phys. Rev. B 108, 032441 (2023).')
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        assert protected(boundary, page, '032441')


def test_publisher_heading_at_hanging_indent_can_end_references():
    with fitz.open() as doc:
        page = doc.new_page(width=450, height=525)
        page.insert_text((42, 82), 'References', fontsize=15, fontname='hebo')
        page.insert_text((42, 121), '[1] A. Smith, Phys. Rev. B 106, 014401 (2022).')
        page.insert_text((42, 150), '[2] B. Jones, Nat. Phys. 19, 84-90 (2023).')
        page.insert_text((62, 165), 'https://example.org/article', fontsize=10)
        page.insert_text((62, 190), "Publisher's Note", fontsize=13, fontname='hebo')
        page.insert_text((62, 211), 'This independent statement should still be translated.', fontsize=10)
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        assert protected(boundary, page, 'example.org/article')
        assert not protected(boundary, page, 'independent statement')


def test_typed_references_continue_across_pages_until_normal_body():
    with fitz.open() as doc:
        page = doc.new_page(width=470, height=550)
        page.insert_text((42, 339), 'References', fontsize=15, fontname='hebo')
        page.insert_text((42, 371), '[1] A. Smith, "Sensor calibration," Technical Report XR-52, 1989.')
        page.insert_text((42, 398), '[2] B. Jones, "Precision probe," U.S. Patent 2,712,100, 1970.')
        page = doc.new_page(width=470, height=550)
        page.insert_text((42, 74), '[3] B. Jones, "Noise analysis," Ph.D. thesis, Ridge University, 2013.')
        page.insert_text((42, 102), '[4] ---, "Measurement method," Technical Report M3, 2018.')
        page.insert_text((42, 140), '[5] Record report XR-52 in the log, then repeat the measurement.')
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        assert protected(boundary, doc[0], 'Precision probe')
        assert protected(boundary, page, 'Measurement method')
        assert not protected(boundary, page, 'repeat the measurement')


def test_two_columns_preserve_numbered_typed_entries_in_column_order():
    with fitz.open() as doc:
        page = doc.new_page(width=740, height=550)
        page.insert_text((35, 300), 'References', fontsize=15, fontname='hebo')
        for x, y, first in ((35, 335, 1), (390, 110, 4)):
            for offset in range(3):
                number = first + offset
                page.insert_text((x, y + offset * 24),
                                 f'[{number}] K. Hale, "Probe {number}," Technical Report P{number}, 1989.', fontsize=9)
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        assert boundary and boundary['column'] == 'both'
        for i in range(1, 7):
            assert protected(boundary, page, f'Probe {i}')


def test_reading_partial_reference_keeps_only_its_text_and_links(tmp_path):
    from linguafloat.document_pdf import translate_reading_pdf
    from test_document_core import job_for
    from test_document_formats import FakeTranslator

    source = tmp_path / 'with-continuation.pdf'
    with fitz.open() as doc:
        page = doc.new_page(width=460, height=550)
        page.insert_text((42, 79), 'Independent body before the references.')
        page.insert_text((42, 146), 'References', fontsize=15, fontname='hebo')
        page.insert_text((42, 174), '[1] A. Smith, "Sensor calibration," Technical Report XR-52, 1989.')
        page.insert_text((42, 198), '[2] B. Jones, "Precision probe," U.S. Patent 2,712,100, 1970.')
        for label, url in (('Independent body', 'https://example.org/body'),
                           ('Precision probe', 'https://example.org/citation')):
            page.insert_link(dict(kind=fitz.LINK_URI, uri=url, **{'from': page.search_for(label)[0]}))
        boundary = pdf_boundary(doc, JobControl(), lambda _: None)
        assert protected(boundary, page, 'XR-52')
        doc.save(source)
    job = job_for(source, pdf_mode='reading', skip_references=True, bilingual_layout='side_by_side')
    job.reference_boundary = boundary
    outputs, _ = translate_reading_pdf(job, FakeTranslator(job), tmp_path, lambda _: None)
    with fitz.open(outputs[0]) as mono, fitz.open(outputs[1]) as dual:
        tail = mono[-1]
        assert 'Precision probe' in tail.get_text() and 'Independent body' not in tail.get_text()
        assert [link['uri'] for link in tail.get_links()] == ['https://example.org/citation']
        sheet = dual[-1]
        right = fitz.Rect(480, 26, sheet.rect.width, sheet.rect.height)
        assert sheet.get_text(clip=right) == tail.get_text()
        assert [l['uri'] for l in sheet.get_links() if right.contains(l['from'])] == ['https://example.org/citation']
