import pymupdf as fitz

from linguafloat.document_core import DocumentError, JobControl
from linguafloat.document_graphics import GraphicAnalyzer, apply_graphics
from linguafloat.document_native_identifiers import bullet_entries, list_envelopes
from test_graphic_density import translator


def test_dense_code_list_does_not_protect_an_ordinary_single_word():
    with fitz.open() as document:
        page = document.new_page()
        font = fitz.Font('helv')
        page.insert_font(fontname='bullet', fontbuffer=font.buffer)
        entries = ['field_a', 'field_b', 'field_c', 'field_d', 'field_e', 'field_f', 'field_g',
                   'field_h', 'scale', 'inspect', 'offset: Measurement at the surface']
        for i, text in enumerate(entries):
            page.insert_text((30, 40 + 14*i), '\u2022 ' + text, fontname='bullet', fontsize=10)
        rows = bullet_entries(page, field_names={'scale', 'offset'})
        by_text = {r['text'].split(' ', 1)[1]: r for r in rows}
        assert by_text['scale']['preserve_box'] == by_text['scale']['box']
        assert 'preserve_box' not in by_text['inspect']
        assert by_text[entries[-1]]['copy_text'].endswith('offset')
        assert by_text[entries[-1]]['preserve_box'][2] < by_text[entries[-1]]['box'][2]
        assert not list_envelopes(page, rows)


def test_native_series_translate_one_head_and_copy_each_distinct_suffix():
    with fitz.open() as src, fitz.open() as dst:
        page = src.new_page(width=320, height=230)
        for i, token in enumerate('ABCDE'):
            y = 48 + 26*i
            page.insert_text((42, y), f'Probe {token}', fontsize=10)
            page.insert_text((100, y), 'Station access', fontsize=10)
            page.insert_text((230, y), str(-3.1-i), fontsize=10)
        area = dict(id='t', kind='table', box=[32, 24, 282, 177])
        viewer = GraphicAnalyzer(None, JobControl(), lambda _: None)
        viewer.discover_areas = lambda *_: [area]
        viewer.ocr = type('Empty', (), {'recognize': lambda *_a, **_k: []})()
        dst.insert_pdf(src)
        calls = []
        client = translator({})
        def translate(text, *args, **kwargs):
            calls.append(text)
            return {'Probe':'\u63a2\u5934', 'Station access':'\u6d4b\u7ad9\u5165\u53e3'}[text]
        client.translate_fragment = translate
        records = apply_graphics(page, dst[0], client, viewer, 'test')
        assert calls.count('Probe') == 1
        assert {'translated'} == {r['status'] for r in records}
        for i, token in enumerate('ABCDE'):
            y = 48 + 26*i
            text = dst[0].get_textbox(fitz.Rect(35, y-14, 95, y+8))
            assert text.strip() == '\u63a2\u5934 ' + token
        for token in ['-3.1', '-4.1', '-5.1']:
            assert token in dst[0].get_text()


def test_location_cell_keeps_inline_acronym_with_its_translation_on_copy():
    with fitz.open() as src, fitz.open() as dst:
        page = src.new_page(width=360, height=230)
        page.insert_text((42, 150), 'Global Positioning System (GPS)', fontsize=10)
        for y in (35, 62, 88, 114):
            page.draw_line((32, y), (325, y), width=.55)
        page.insert_text((42, 54), 'Sensor', fontsize=10)
        page.insert_text((112, 54), 'Location', fontsize=10)
        page.insert_text((42, 80), 'Device one', fontsize=10)
        page.insert_text((112, 80), 'Left side, near GPS', fontsize=10)
        page.insert_text((275, 80), '-3.1', fontsize=10)
        page.insert_text((42, 106), 'Device two', fontsize=10)
        page.insert_text((112, 106), 'Right side', fontsize=10)
        page.insert_text((275, 106), '-4.9', fontsize=10)
        a = GraphicAnalyzer(None, JobControl(), lambda _: None)
        a.discover_areas = lambda *_: [dict(id='t', kind='table', box=[31, 35, 326, 114])]
        a.ocr = type('Empty', (), {'recognize': lambda *_a, **_k: []})()
        dst.insert_pdf(src)
        t = translator({'Sensor': '\u4f20\u611f\u5668', 'Location': '\u4f4d\u7f6e',
                        'Device one': '\u8bbe\u5907\u4e00', 'Device two': '\u8bbe\u5907\u4e8c',
                        'Left side, near': '\u5de6\u4fa7\uff0c\u9760\u8fd1',
                        'Right side': '\u53f3\u4fa7'})
        apply_graphics(page, dst[0], t, a, 'test')
        copy = dst[0].get_textbox(fitz.Rect(39, 63, 318, 87))
        assert '\u5de6\u4fa7\uff0c\u9760\u8fd1 GPS' in ' '.join(copy.split()), repr(copy)
        assert '-3.1' in copy and copy.count('GPS') == 1


def test_acronym_layout_does_not_take_a_different_size_or_distant_token():
    from linguafloat.document_graphics import inline_table_acronym

    def word(text, x, size=10):
        return dict(text=text, box=[x, 30, x+13, 40], size=size, plain_native=True)

    line = dict(source='native', horizontal=True, baseline=39)
    words = [word('Located', 10), word('near', 25), word('GPS', 40)]
    assert inline_table_acronym(line, words, {'GPS'})['literal_suffix'] == 'GPS'
    assert not inline_table_acronym(line, words[:2] + [word('GPS', 58)], {'GPS'})
    assert not inline_table_acronym(line, words[:2] + [word('GPS', 40, 6)], {'GPS'})


def test_wrapped_figure_name_needs_both_caption_and_clear_background():
    from linguafloat.document_graphics import boxed_figure_name, join_horizontal_labels

    with fitz.open() as doc:
        page = doc.new_page(width=300, height=220)
        area = dict(box=[30, 20, 260, 150])
        page.insert_text((30, 170), 'Figure 1: North Valley survey area.', fontsize=8)
        a = dict(text='North', box=[106, 52, 146, 62], source='ocr', confidence=.99, horizontal=True)
        b = dict(text='Valley', box=[105, 64, 147, 74], source='ocr', confidence=.99, horizontal=True)
        lines = [dict(row, words=[row]) for row in (a, b)]
        assert [r['text'] for r in join_horizontal_labels(lines, boxed_name=boxed_figure_name(page, area))] == ['North Valley']
        page.draw_line((99, 63), (151, 63), width=.7)
        assert len(join_horizontal_labels(lines, boxed_name=boxed_figure_name(page, area))) == 2


def test_definition_evidence_is_bound_to_the_same_distinct_series_members():
    from linguafloat.document_graphics import series_definitions

    series = ('Probe A', 'Probe B', 'Probe C')
    assert series_definitions(series, ['Probe A: probe sensor x-axis', 'Probe A: probe sensor y-axis',
                                        'Probe B extra: probe sensor unit', 'Probe C: unrelated note']) == []
    rows = [f'{name}: probe sensor x-axis' for name in series]
    assert series_definitions(series, rows + ['Probe A1: wrong device']) == rows


def test_series_uses_written_category_only_when_all_definition_sources_agree():
    from linguafloat.document_graphics import written_series_category

    rows = ['Opt A: optical x-axis', 'Opt B: optical y-axis', 'Opt C: optical z-axis']
    assert written_series_category('Opt', 'Vector sensors', rows,
                                   ['Three optical sensors were installed.']) == 'optical sensors'
    assert written_series_category('Opt', 'Vector sensors', rows[:-1]+['Opt C: acoustic x-axis'],
                                   ['Three optical sensors were installed.']) == ''
    assert written_series_category('Opt', 'Vector sensors', rows,
                                   ['Optical bands are indicated.']) == ''


def test_figure_legend_requires_unique_source_swatches_and_keeps_good_axes():
    from linguafloat.document_graphic_layout import plot_legend_rows

    with fitz.open() as document:
        page = document.new_page(width=400, height=240)
        words = []
        for i, color in enumerate(((1,0,0), (0,0,1), (0,.6,0))):
            y = 52 + 14*i
            page.draw_line((246, y+5), (266, y+5), color=color, width=.65)
            words.append(dict(text=f'Series {i+1}', box=[270, y, 312, y+10], confidence=.99,
                              horizontal=True, rotation=0))
        area = dict(id='fig', kind='figure', box=[28, 20, 326, 190])
        assert plot_legend_rows(page, area, words) == {row['text'] for row in words}
        words[0]['confidence'] = .91
        assert plot_legend_rows(page, area, words) == {row['text'] for row in words}
        assert not plot_legend_rows(page, area, [dict(row, box=list(fitz.Rect(row['box'])+(-60,0,-60,0)))
                                                 for row in words])


def test_figure_side_legend_retains_source_keys_and_plot_when_one_label_will_not_fit():
    from linguafloat.document_graphics import graphic_font_resolver
    import pytest

    try:
        graphic_font_resolver('msyh', 'times')
    except DocumentError:
        pytest.skip('Local figure fonts unavailable')
    with fitz.open() as source, fitz.open() as target:
        page = source.new_page(width=510, height=300)
        x = 221
        for i, color in enumerate(((1,0,0), (0,0,1), (0,.6,0))):
            y = 66 + 16*i
            page.draw_line((196,y-3.5), (216,y-3.5), width=.6, color=color)
            page.insert_text((x,y), f'Series {i+1}', fontsize=8)
        page.insert_text((125,161), 'Yield', fontsize=8)
        page.draw_line((58,125),(160,95), color=(0,0,1))
        area = dict(kind='figure', id='graph', box=[38,33,307,178])
        viewer = GraphicAnalyzer(None, JobControl(), lambda _: None)
        viewer.discover_areas = lambda *_: [area]
        viewer.ocr = type('Empty', (), {'recognize': lambda *_a, **_k: []})()
        target.insert_pdf(source)
        client = translator({'Series':'\u4f20\u611f\u5668\u6838\u5fc3\u6d4b\u5b9a\u8bd5\u9a8c\u7cfb\u5217'*2, 'Yield':'\u4ea7\u91cf'})
        client.job.workflow = 'graphics'
        client.job.chinese_font = 'msyh'
        client.job.latin_font = 'times'
        records = apply_graphics(page, target[0], client, viewer, 'test')
        assert [r['status'] for r in records].count('legend') == 3
        assert '\u4ea7\u91cf' in target[0].get_text()
        original_legend = fitz.Rect(188,50,272,108)
        assert page.get_pixmap(clip=original_legend).samples == target[0].get_pixmap(clip=original_legend).samples


def test_bad_legend_member_preserves_entire_legend_but_not_independent_axis(monkeypatch):
    from test_graphic_density import analyzer

    discover = GraphicAnalyzer.discover

    def with_uncertainty(self, *args, **kwargs):
        areas = discover(self, *args, **kwargs)
        for region in areas[0]['regions']:
            if region.get('source_line') == 'Series 2':
                region.update(confidence=.92, reason='OCR 置信度不足，请校对原文')
        return areas

    monkeypatch.setattr(GraphicAnalyzer, 'discover', with_uncertainty)
    with fitz.open() as source, fitz.open() as target:
        page = source.new_page(width=365, height=220)
        for index, color in enumerate(((1, 0, 0), (0, 0, 1), (0, .6, 0)), 1):
            y = 50 + 16 * index
            page.draw_line((196, y-3.5), (216, y-3.5), width=.6, color=color)
            page.insert_text((221, y), f'Series {index}', fontsize=8)
        page.insert_text((125, 161), 'Yield', fontsize=8)
        target.insert_pdf(source)
        client = translator({'Series': '\u7ec4', 'Yield': '\u4ea7\u91cf'})
        client.job.workflow = 'graphics'
        a = analyzer([38, 33, 307, 178])
        records = apply_graphics(page, target[0], client, a, 'test')
        assert {r['source_line']: r['status'] for r in records if r.get('plot_legend')} == {
            'Series 1': 'not_applied', 'Series 2': 'needs_review', 'Series 3': 'not_applied'}
        assert '\u4ea7\u91cf' in target[0].get_text()
        clip = fitz.Rect(188, 50, 272, 108)
        assert page.get_pixmap(clip=clip).samples == target[0].get_pixmap(clip=clip).samples
