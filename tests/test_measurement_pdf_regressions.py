import io

import pymupdf as pdf
import pytest

from linguafloat.document_references import _numbered_citation_evidence


@pytest.mark.parametrize('locator', [
    'Rev. Sci. Instrum. 85 (7) (2014) 071301.',
    'J. Alloy. Compd. 429 (1–2) (2007) 357–364.',
    'Materials 16(15) (2023) 5238.',
    'Rev. Sci. Instrum. 85 (7) (2014).',
])
def test_volume_issue_year_is_publication_evidence(locator):
    assert _numbered_citation_evidence([
        '[1] A. Author, B. Writer, Measurement of a magnetic field,', locator,
        '[2] C. Reader, The second article, Journal 15 (2023) 100–101.',
    ], start=1)


def test_numbered_experiment_notes_are_not_references():
    assert not _numbered_citation_evidence([
        '[1] A. Author, repeat the measurements on channels 12 (7) (2023) 5238.',
        '[2] C. Reader, consult internal notes and sample 451 (2) (2024) 15–16.',
    ], start=1)


def test_save_compacts_repeated_forms_without_merging_different_masks(tmp_path):
    from PIL import Image
    from linguafloat.document_pdf import save_composed_pdf

    def png(value, mode):
        stream = io.BytesIO()
        Image.effect_noise((256, 256), 70).convert(mode).save(stream, 'PNG') if value is None else Image.new(mode, (256, 256), value).save(stream, 'PNG')
        return stream.getvalue()

    raster = png(None, 'RGB')
    with pdf.open() as book:
        for opacity in (255, 90, 255, 90, 255, 90):
            with pdf.open() as panel:
                page = panel.new_page(width=120, height=120)
                page.insert_image(page.rect, stream=raster, mask=png(opacity, 'L'))
                sheet = book.new_page(width=120, height=120)
                sheet.show_pdf_page(sheet.rect, panel, 0)
                sheet.insert_link({'kind': pdf.LINK_URI, 'from': sheet.rect, 'uri': 'https://example.org'})
        original = tmp_path / 'one-pass.pdf'
        book.save(original, garbage=4, deflate=True)
        output = tmp_path / 'compacted.pdf'
        save_composed_pdf(book, output)
    with pdf.open(original) as before, pdf.open(output) as after:
        assert after[0].get_pixmap().samples != after[1].get_pixmap().samples
        for a, b in zip(before, after, strict=True):
            assert a.get_pixmap().samples == b.get_pixmap().samples
            assert a.get_links()[0]['uri'] == b.get_links()[0]['uri']
        assert len({i[0] for page in after for i in page.get_images()}) == 2


def test_graphic_side_panel_shows_only_witnessed_labels_and_compacts_font(tmp_path):
    from pathlib import Path
    from linguafloat.document_graphic_layout import add_side_legend
    from linguafloat.document_pdf import save_composed_pdf

    if not Path('C:/Windows/Fonts/simsun.ttc').is_file():
        pytest.skip('Windows SimSun is required for the full font regression')
    with pdf.open() as original, pdf.open() as output:
        source = original.new_page(width=300, height=400)
        rect = source.rect
        source.draw_rect(pdf.Rect(60, 50, 175, 84))
        source.insert_text((75, 70), 'Measure field')
        source.insert_text((75, 110), 'Verify calibration')
        output.insert_pdf(original)
        target = output[0]
        before = target.get_pixmap().samples
        confirmed = dict(kind='figure', status='needs_review', translation='测量磁场',
                         verified_excerpt='Measure field', preview_box=[74, 59, 142, 72], legend_eligible=True)
        unlocated = dict(kind='figure', status='needs_review', translation='验证校准',
                         source_line='Verify calibration', legend_eligible=True)
        assert add_side_legend(target, source, [confirmed, unlocated], ('simsun', 'times'), require_witness=True) == [confirmed]
        assert unlocated['status'] == 'needs_review'
        assert len(target.get_images()) == 1
        assert target.get_pixmap(clip=rect).samples == before
        full = tmp_path / 'uncompacted.pdf'
        output.save(full, garbage=4, deflate=True)
        final = tmp_path / 'delivered.pdf'
        save_composed_pdf(output, final)
    assert final.stat().st_size < full.stat().st_size / 10
    with pdf.open(full) as a, pdf.open(final) as b:
        assert a[0].get_pixmap().samples == b[0].get_pixmap().samples
        assert a[0].get_text() == b[0].get_text()
        assert 'Measure field：测量磁场' in b[0].get_text()
        assert '验证校准' not in b[0].get_text()


@pytest.mark.parametrize('selection,line,answer,allowed', [
    ('Yes', 'Yes', ['Yes'], True),
    ('Conventional degaussing,', 'Conventional degaussing,', ['Conventional degaussing,'], True),
    ('Apply the coil current', 'Apply the coil current I,', ['Apply the coil current'], True),
    ('Degaussing under the regulation field estimate', 'Degaussing under the regulation field estimate',
     ['Degaussing under the', 'regulation field estimate'], True),
    ('Apply the coil current', 'Apply the coil current I,', ['Apply the coil current J'], False),
    ('field', 'residual field Bdi', ['field'], False),
    ('1 nT', '1 nT', ['1 nT'], False),
])
@pytest.mark.parametrize('origin', ['ocr', 'mixed'])
def test_unsafe_graphic_ink_requires_an_independent_read_of_exact_excerpt(selection, line, answer, allowed, origin):
    from types import SimpleNamespace
    from linguafloat.document_graphics import corroborated_graphic_excerpt

    def recognize(*args, single_line, **kwargs):
        if single_line and len(answer) > 1:
            return []
        return [dict(text=x, horizontal=True, confidence=.99, box=[10, 10+i*11, 130, 20+i*11])
                for i, x in enumerate(answer)]

    with pdf.open() as doc:
        page = doc.new_page()
        region = dict(kind='figure', source=origin, text=selection, source_line=line, box=[9, 9, 131, 34])
        assert corroborated_graphic_excerpt(page, region, SimpleNamespace(ocr=SimpleNamespace(recognize=recognize))) is allowed


@pytest.mark.parametrize('nearby,readings,wanted', [
    ('|Qa-Qb|→0', ['adjust the current to increase'], 'adjust the current to increase'),
    ('Qb=Qa', ['adjust the current to increase'], 'adjust the current to increase'),
    ('Measured at Qb laboratory', ['adjust the current to increase'], None),
    ('Qb=Qa', ['adjust the current to decrease'], None),
])
def test_figures_translate_prose_without_retyping_a_formula_symbol(nearby, readings, wanted):
    from types import SimpleNamespace
    from linguafloat.document_graphics import figure_prose_witnesses

    text = 'adjust the current to increase Qb'
    bounds = [20, 20, 143, 32]
    words = [dict(text=w, confidence=.99, box=[20+20*i, 20, 37+20*i, 32]) for i,w in enumerate(text.split())]
    line = dict(text=text, source='ocr', box=bounds, words=words)
    candidate = dict(id='label', kind='figure', source='ocr', text=text, source_line=text, box=bounds)

    def recognize(*args, **kw):
        return [dict(text=t, box=[19, 20, 117, 32], confidence=.99, horizontal=True) for t in readings]

    with pdf.open() as doc:
        page = doc.new_page()
        texts = [line, dict(text=nearby, source='ocr', confidence=.99)]
        witnesses = figure_prose_witnesses(page, texts, [candidate], SimpleNamespace(ocr=SimpleNamespace(recognize=recognize)), {})
        assert witnesses.get('label', {}).get('text') == wanted
        if wanted:
            assert witnesses['label']['preview_box'] == bounds
            assert witnesses['label']['symbol_image'] is True


@pytest.mark.parametrize('marker_count,first_wrap,expected', [(2,True,2), (2,False,2), (1,True,0), (0,False,0)])
def test_boxed_plot_legend_pairs_whole_wrapped_labels_with_sample_markers(marker_count, first_wrap, expected):
    from linguafloat.document_graphics import boxed_plot_labels

    with pdf.open() as doc:
        page = doc.new_page(width=340,height=200)
        page.draw_rect(pdf.Rect(50,50,155,84),width=.7)
        if marker_count:
            page.draw_circle(pdf.Point(55,60),2,fill=(1,0,0),color=(1,0,0))
        if marker_count==2:
            page.draw_circle(pdf.Point(55,76),2,fill=(0,0,1),color=(0,0,1))
        labels = [('Average residual', 51, 60), ('magnetic field', 59, 67)] if first_wrap else [('Average residual field',55,63)]
        labels += [('Residual flux density',72,81)]
        area = dict(id='figure', box=[40,40,180,100], lines=[dict(text=text,box=[61,top,145,bottom],confidence=.99)
                    for text,top,bottom in labels])
        grouped = boxed_plot_labels(page,area)
        rows = [r for _,entries in grouped for r in entries]
        assert len(rows)==expected
        if expected:
            assert rows[0]['text']==('Average residual magnetic field' if first_wrap else 'Average residual field')
            assert rows[1]['text']=='Residual flux density'
            assert rows[0]['preview_box'][0]<55<rows[0]['box'][0]
