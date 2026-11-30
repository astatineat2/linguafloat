from types import SimpleNamespace

import pymupdf as fitz
import pytest

from linguafloat.document_graphic_layout import native_grid_cells, native_table_regions
from linguafloat.document_native_identifiers import bullet_entries, list_envelopes, restore_field_copy, table_field_cells
from linguafloat.document_clip import show_source_region
from linguafloat.document_core import DocumentJob, JobControl
from linguafloat.document_graphics import GraphicAnalyzer, apply_graphics


def test_segmented_vertical_table_requires_native_row_and_cell_evidence():
    with fitz.open() as doc:
        page = doc.new_page(width=360, height=240)
        for row, y in enumerate((40, 55, 70, 85)):
            for x in (25, 105, 160, 330):
                page.draw_line((x, y), (x, y + 15), width=.4)
            page.insert_text((36, y + 11), f'sensor_a_{row}', fontsize=10)
            page.insert_text((121, y + 11), 'nT', fontsize=10)
            page.insert_text((167, y + 11), 'Local field measurement', fontsize=10)
        page.insert_text((25, 121), 'Table notes are not a data row.', fontsize=10)
        area, = native_table_regions(page)
        assert area['box'] == [25, 40, 330, 100]
        cells = native_grid_cells(page, area)
        assert [(c['row'], c['column']) for c in cells] == [
            (row, col) for row in range(1, 5) for col in range(1, 4)]
        assert all(c['native_reliable'] for c in cells)


def test_vertical_decorations_and_text_crossing_a_rule_are_not_cells():
    with fitz.open() as doc:
        page = doc.new_page(width=360, height=240)
        for x in (25, 105, 160, 330):
            page.draw_line((x, 30), (x, 110), width=.4)
        for y in (45, 60, 75, 90):
            page.insert_text((31, y), 'A continuous sentence across the marked columns.', fontsize=10)
        assert native_table_regions(page) == []


def key_with_vector_separator(page, x, y, left, right):
    page.insert_text((x, y), left, fontsize=10)
    end = x + fitz.get_text_length(left, fontsize=10)
    page.draw_line((end+.25, y), (end+2.9, y), width=.35)
    page.insert_text((end+3.3, y), right, fontsize=10)


def test_bullets_keep_column_order_and_do_not_claim_a_normal_sentence():
    with fitz.open() as doc, fitz.open() as output:
        page = doc.new_page(width=520, height=220)
        font = fitz.Font('helv')
        page.insert_font(fontname='bullet', fontbuffer=font.buffer)
        for y in (45, 65, 85):
            for index, x in enumerate((30, 195, 350)):
                page.insert_text((x, y), '\u2022', fontname='bullet', fontsize=10)
                key_with_vector_separator(page, x+9, y, 'sensor', f'c{index}')
        page.insert_text((30, 110), '\u2022 use the gradient here', fontname='bullet', fontsize=10)
        page.draw_line((44, 111), (99, 111), width=.35)
        rows = bullet_entries(page)
        fields = [r for r in rows if 'preserve_box' in r]
        assert [r['copy_text'] for r in fields] == [f'\u2022 sensor_c{col}' for col in range(3) for _ in range(3)]
        assert not next(r for r in rows if 'the gradient' in r['text']).get('preserve_box')
        # A nearby prose bullet prevents treating the combined region as an
        # entirely immutable list. Individual proven keys remain protected.
        assert list_envelopes(page, rows) == []
        envelope, = list_envelopes(page, fields)
        assert envelope['box'][3] < 100
        result = output.new_page(width=520, height=220)
        for row in fields:
            rect = fitz.Rect(row['box'])
            show_source_region(result, rect, doc, 0, actual_text=row['copy_text'])
            assert result.get_textbox(rect).strip() == row['copy_text']
            opt = dict(clip=rect, matrix=fitz.Matrix(2, 2))
            # Clip edges may round by one device pixel, without changing ink.
            assert result.get_pixmap(**opt).samples == page.get_pixmap(**opt).samples


def test_table_fields_change_copy_text_but_leave_units_and_descriptions():
    with fitz.open() as doc, fitz.open() as output:
        page = doc.new_page(width=360, height=180)
        for y in (25, 40, 55):
            for x in (20, 95, 153, 340):
                page.draw_line((x, y), (x, y+15), width=.4)
            key_with_vector_separator(page, 26, y+11, 'bus', 'voltage')
            page.insert_text((101, y+11), 'rad', fontsize=10)
            page.insert_text((161, y+11), 'Local field measurement', fontsize=10)
        area, = native_table_regions(page)
        cells = native_grid_cells(page, area)
        fields = table_field_cells(page, cells)
        assert len(fields) == 6
        output.insert_pdf(doc)
        restore_field_copy(page, output[0], fields)
        assert output[0].get_text().count('bus_voltage') == 3
        assert output[0].get_text().count('Local field measurement') == 3
        assert output[0].get_text().count('rad') == 3


def test_painted_header_rule_does_not_hide_the_rest_of_a_vertical_table():
    with fitz.open() as doc:
        page = doc.new_page(width=360, height=200)
        for index, (top, bottom) in enumerate(((30.2, 44.8), (45.2, 60), (60, 75), (75, 90))):
            for x in (20, 95, 155, 330):
                page.draw_line((x, top), (x, bottom), width=.4)
            for x, text in zip((28, 104, 166), ('Field', 'Units', 'Description') if not index else
                               (f'sensor_a_{index}', 'nT', 'Local field measurement')):
                page.insert_text((x, bottom-4.5), text, fontsize=9)
        for y in (30, 45, 90):
            page.draw_line((20, y), (330, y), width=.4)
        area, = native_table_regions(page)
        assert area['evidence'] == 'native-vertical-table-rules'
        assert len(native_grid_cells(page, area)) == 12


def test_graphics_followup_sends_descriptions_not_fields_or_units():
    with fitz.open() as doc, fitz.open() as output:
        page = doc.new_page(width=360, height=180)
        for y in (25, 43, 61):
            for x in (20, 100, 153, 340):
                page.draw_line((x, y), (x, y+18), width=.4)
            key_with_vector_separator(page, 26, y+12, 'bus', 'voltage')
            page.insert_text((110, y+12), 'rad', fontsize=10)
            page.insert_text((163, y+12), 'Local field measurement', fontsize=10)
        control = JobControl()
        analyzer = GraphicAnalyzer(None, control, lambda _: None)
        analyzer.discover_areas = lambda page, _: [dict(a, id='fixture') for a in native_table_regions(page)]
        job = DocumentJob('fixture.pdf', 'fixture-output', {}, workflow='graphics', translate_tables=True)

        def translate(text, *args, **kwargs):
            assert text == 'Local field measurement'
            return '\u5c40\u90e8\u573a\u6d4b\u91cf'

        translator = SimpleNamespace(job=job, control=control, translate_fragment=translate)
        fields = table_field_cells(page, native_grid_cells(page, native_table_regions(page)[0]))
        output.insert_pdf(doc)
        restore_field_copy(page, output[0], fields)
        records = apply_graphics(page, output[0], translator, analyzer, 'fixture')
        assert [(r['row'], r['column'], r['status']) for r in records] == [
            (row, 3, 'translated') for row in range(1, 4)]
        text = output[0].get_text()
        assert text.count('\u5c40\u90e8\u573a\u6d4b\u91cf') == text.count('bus_voltage') == text.count('rad') == 3


@pytest.mark.parametrize('height, fonts', [(18, {}), (12, {'chinese_font': 'msyh', 'latin_font': 'times'})])
def test_native_data_cell_moves_inline_literals_with_the_description(height, fonts):
    from collections import Counter
    from linguafloat.document_fonts import FontPolicyError, validate_fonts

    if fonts:
        try:
            validate_fonts(*fonts.values())
        except FontPolicyError:
            pytest.skip('Selected Windows fonts unavailable')

    with fitz.open() as doc, fitz.open() as output:
        page = doc.new_page(width=370, height=200)
        descriptions = ['current sensor: aircraft radio 1', 'GPS altitude (WGS-84)',
                        'voltage sensor: board (+)', 'board pressure 7', 'long description 3']
        expected = dict(zip(descriptions, ['\u7535\u53f0 1 \u7684\u7535\u6d41',
            'GPS \u9ad8\u5ea6 (WGS-84)', '\u7535\u538b (-)', '\u538b\u5f3a 9', '\u8bf4\u660e'*100+' 3']))
        for row, text in enumerate(descriptions):
            y = 25+row*height
            for x in (20, 100, 145, 350):
                page.draw_line((x, y), (x, y+height), width=.4)
            page.insert_text((26, y+height-4), f'sensor_row_{row}', fontsize=10)
            page.insert_text((110, y+height-4), 'nT', fontsize=10)
            page.insert_text((152, y+height-4), text, fontsize=10)
        page.insert_text((152, 140), 'Unrelated text 5', fontsize=10)
        control = JobControl()
        analyzer = GraphicAnalyzer(None, control, lambda _: None)
        analyzer.discover_areas = lambda p, _: [dict(a, id='fixture') for a in native_table_regions(p)]
        job = DocumentJob('fixture.pdf', 'fixture-output', {}, workflow='graphics', translate_tables=True, **fonts)
        requests = []

        def translate(text, *args, **kwargs):
            requests.append(text)
            return expected.get(text, '\u8bd1\u6587')

        translator = SimpleNamespace(job=job, control=control, translate_fragment=translate)
        output.insert_pdf(doc)
        records = apply_graphics(page, output[0], translator, analyzer, 'fixture')
        assert Counter(requests) == Counter(descriptions)
        assert [(r['row'], r['column'], r['status']) for r in sorted(records, key=lambda r: r['row'])] == [
            (1, 3, 'translated'), (2, 3, 'translated'), (3, 3, 'needs_review'),
            (4, 3, 'needs_review'), (5, 3, 'needs_review')]
        area, = native_table_regions(page)
        cells = native_grid_cells(page, area)
        def read_cell(p, bounds):
            return ' '.join(w[4] for w in p.get_text('words', sort=True)
                            if bounds.contains((fitz.Rect(w[:4]).tl+fitz.Rect(w[:4]).br)/2))
        for c in cells:
            box = fitz.Rect(c['box'])
            original = read_cell(page, box)
            current = read_cell(output[0], box)
            wanted = expected[original] if c['column'] == 3 and c['row'] <= 2 else original
            assert ''.join(current.split()) == ''.join(wanted.split())
        assert 'Unrelated text 5' in output[0].get_text()


def test_native_description_does_not_flatten_a_superscript_or_grab_a_neighboring_label():
    with fitz.open() as doc:
        page = doc.new_page(width=420, height=170)
        for row in range(3):
            y = 25+row*22
            for x in (20, 100, 145, 395):
                page.draw_line((x, y), (x, y+22), width=.4)
            page.insert_text((26, y+15), f'sensor_row_{row}', fontsize=10)
            page.insert_text((110, y+15), 'nT', fontsize=10)
        y = 40
        phrase = 'Variance of B'
        page.insert_text((152, y), phrase, fontsize=10)
        page.insert_text((152+fitz.get_text_length(phrase, fontsize=10), y-4), '2', fontsize=6)
        page.insert_text((152, 62), 'Primary sensor 5', fontsize=10)
        page.insert_text((152, 84), 'Backup sensor 9', fontsize=10)
        page.insert_text((152, 116), 'Previous table: reference sensor 2', fontsize=10)
        analyzer = GraphicAnalyzer(None, JobControl(), lambda _: None)
        analyzer.discover_areas = lambda p, _: [dict(a, id='fixture') for a in native_table_regions(p)]
        area, = analyzer.discover(page, 'fixture', kinds={'table'})
        assert {r['text'] for r in area['regions'] if r.get('whole_description')} == {
            'Primary sensor 5', 'Backup sensor 9'}
        assert all('Previous table' not in r['text'] for r in area['regions'])
        assert all('2' not in r['text'] for r in area['regions'])
