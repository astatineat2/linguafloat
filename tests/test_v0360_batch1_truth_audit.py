"""Batch 1 regression witnesses, including saved bilingual panels and raster scans."""
import json
from contextlib import closing
from pathlib import Path
import sys
from types import SimpleNamespace as NS

import pymupdf as pdf
import pytest

from linguafloat import document_scan_layout as scan
from linguafloat.document_core import DocumentJob, DocumentTranslator, JobControl, JobStore
from linguafloat.document_quantities import assess

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import pdf_blind_audit as audit


def _caption(page, token, confidence, label):
    text = f'Fig. 11. The measured values of {token} are plotted for each sample above the transition.'
    page.insert_text((20, 100), text, fontsize=9, render_mode=3)
    line = dict(box=[16, 85, 550, 105], text=text, horizontal=True, confidence=confidence)
    area = dict(label=label, box=line['box'], confidence=.95)
    return [line], [area]


@pytest.mark.parametrize('token', ['T/T_N', 'T/TN', 'X/X_Y', 'T/T =0.51; ●, T/TN =1.12',
                                   'a=b', '○', '◆', '×', '3d⁴4s²', '3d^4 4s^2'])
@pytest.mark.parametrize('confidence,label', [(.93, 'figure_caption'), (.99, 'table_caption')])
def test_p11_caption_cannot_use_plain_text_even_at_high_confidence(token, confidence, label):
    with pdf.open() as doc:
        page = doc.new_page()
        lines, areas = _caption(page, token, confidence, label)
        region, = scan.build_regions(page, 'scan_ocr', lines, areas)
        assert region['reason'] and not region.get('preserved') and not region.get('context')


def test_consensus_cannot_reopen_dangerous_caption():
    with pdf.open() as doc:
        page = doc.new_page()
        lines, areas = _caption(page, 'T/TN', .99, 'figure_caption')
        page.insert_text((20, 100), lines[0]['text'], fontsize=9)
        # Supply agreeing raster observations on an actual image with invisible OCR.
        image = page.get_pixmap(matrix=pdf.Matrix(3, 3)).tobytes()
        p = doc.new_page()
        p.insert_image(p.rect, stream=image)
        _caption(p, 'T/TN', .99, 'figure_caption')
        analyzer = NS(table_analyzer=None, translator=NS(control=JobControl()),
                      emit=lambda _: None, ocr=NS(recognize=lambda *a, **k: lines))
        region, = scan.ScanAnalyzer.build(analyzer, p, 'scan_ocr', lines, areas, 'hash')
        assert region['reason'] and not region.get('preserved')


@pytest.mark.parametrize('token,confidence', [('samples', .99), ('and/or', .93), ('α peaks', .93)])
def test_plain_and_relaxed_prose_remain_eligible(token, confidence):
    with pdf.open() as doc:
        page = doc.new_page()
        lines, areas = _caption(page, token, confidence, 'figure_caption')
        region, = scan.build_regions(page, 'scan_ocr', lines, areas)
        assert not region['reason']


def test_exponent_separates_only_an_ascii_digit_after_a_converted_run():
    font = pdf.Font('china-s')
    assert scan._normalize_scan_glyphs('3d⁴4s²', font) == '3d^4 4s²'
    assert scan._normalize_scan_glyphs('x⁻⁵6y 10⁻⁵ eV 3d⁴', font) == 'x^-5 6y 10^-5 eV 3d^4'
    assert scan._normalize_scan_glyphs('x²3', font) == 'x²3'


def test_numeric_counts_distinguish_extra_missing_percent_and_unchanged():
    source = 'The 4-meV peak in the 3d band is 4% at 7 K.'
    bad = '4-meV 峰与 4-meV 峰均位于 3d 带，3d 带为 4%。'
    assert assess(source, bad)[0]
    diff = scan._describe_numeric_mismatch(source, bad)
    for value in ('4', '3'):
        assert f'多出 {value}（原文 1 次，译文 2 次）' in diff
    assert '缺失 7（原文 1 次，译文 0 次）' in diff and '4%' not in diff
    assert '缺失 4%' in scan._describe_numeric_mismatch('4%', '4')
    assert not scan._describe_numeric_mismatch('3d at 4 meV', '4 meV 的 3d')


@pytest.mark.parametrize('mode', ['plain', 'context', 'atomic', 'shared'])
@pytest.mark.parametrize('retry_ok', [True, False])
def test_only_one_numeric_retry_preserves_context_and_rechecks_result(mode, retry_ok):
    source, bad, good = 'The 4-meV peak.', '4-meV 峰与 4-meV 峰', '4-meV 峰'
    calls = []
    def fragment(text, context, *, part, validate):
        calls.append(context)
        value = bad if len(calls) == 1 and mode != 'plain' else good if retry_ok else bad
        if mode != 'shared':
            validate(value)
        return value

    with pdf.open() as doc:
        page = doc.new_page(width=300, height=150)
        page.insert_text((30, 50), source, fontsize=10)
        line = dict(text=source, box=[25, 35, 160, 55])
        region = dict(line, lines=[line], atomic=mode == 'atomic')
        if mode != 'plain':
            region['context'] = 'Keep peak names.'
        translator = NS(control=JobControl(), job=NS(target='zh-CN'), translate=lambda _: bad,
                        translate_fragment=fragment)
        output, retained, placed = scan.translate_scan_page(
            doc, 0, 'scan_ocr', NS(regions=lambda *a: [region]), 'hash', translator, lambda _: None)
        with output:
            assert len(calls) == (1 if mode == 'plain' else 2)
            assert '多出 4（原文 1 次，译文 2 次）' in calls[-1] and '前者' in calls[-1]
            if mode != 'plain':
                assert 'Keep peak names.' in calls[-1]
            if retry_ok:
                assert not retained and placed[0]['text'] == good
                assert '峰' in output[0].get_text()
            else:
                assert not placed and retained[0]['status'] == 'untranslated'
                assert source in output[0].get_text()


def test_plain_retry_replays_from_cache_and_rejects_stale_repair(tmp_path):
    source, bad, good = 'The 4-meV peak.', '4-meV 峰与 4-meV 峰', '4-meV 峰'
    calls = []

    def create(**kwargs):
        calls.append(kwargs['input'][-1]['content'])
        return NS(output_text=bad if len(calls) == 1 else good)

    job = DocumentJob(str(tmp_path / 'scan.pdf'), str(tmp_path),
                      dict(id='test', base_url='https://example.invalid/v1', model='test', api_mode='responses'),
                      job_id='batch1')
    with pdf.open() as doc, closing(JobStore(tmp_path / 'cache.db')) as store:
        page = doc.new_page(width=300, height=150)
        page.insert_text((30, 50), source, fontsize=10)
        line = dict(text=source, box=[25, 35, 160, 55])
        analyzer = NS(regions=lambda *args: [dict(line, lines=[line])])
        hits = []

        def run():
            translator = DocumentTranslator(job, '', store, JobControl(), lambda _: None,
                                            NS(responses=NS(create=create)))
            output, retained, placed = scan.translate_scan_page(
                doc, 0, 'scan_ocr', analyzer, 'hash', translator, lambda _: None)
            with output:
                hits.append(translator.hits)
                return retained, [p['text'] for p in placed]

        assert run() == ([], [good])
        assert '多出 4' in json.loads(calls[1])['context']
        job.relayout_only = True
        assert run() == ([], [good])
        assert hits == [0, 2]
        key, = store.db.execute('SELECT key FROM cache WHERE value=?', (good,)).fetchone()
        store.put(key, bad)
        retained, placed = run()
        assert not placed and retained[0]['status'] == 'untranslated'
        assert store.get(key) is None and len(calls) == 2


def _save_panels(folder, original, target):
    paths = [folder / name for name in ('original.pdf', 'mono.pdf', 'dual.pdf')]
    original.save(paths[0])
    target.save(paths[1])
    with pdf.open() as dual:
        for i, page in enumerate(original):
            w, h = page.rect.width, page.rect.height
            sheet = dual.new_page(width=2*w+20, height=h+26)
            sheet.insert_text((10, 16), f'Original {i+1} | Translation 1/1', fontsize=9)
            sheet.show_pdf_page(pdf.Rect(0, 26, w, h+26), original, i)
            sheet.show_pdf_page(pdf.Rect(w+20, 26, 2*w+20, h+26), target, i)
        dual.save(paths[2])
    return paths


def _report(paths, exit_code):
    out = paths[0].with_name('audit.json')
    assert audit.main([*map(str, paths), '--json', str(out)]) == exit_code
    return json.loads(out.read_text('utf8'))


def test_union_includes_boundary_and_counts_interruptions_before_dedup(tmp_path):
    with pdf.open() as doc:
        for i in range(3):
            doc.new_page(width=200, height=100).insert_text((20, 80), 'Control')
        paths = _save_panels(tmp_path, doc, doc)
    rows = [dict(page=1, box=[10*i, 0, 10*i+10, 10]) for i in range(10)]
    rows += [dict(page=2, box=[0, 0, 30, 20], status='untranslated')] * 5
    rows += [dict(page=2, box=[0, 0, 200, 100], status='preserved')]
    rows += [dict(page=3, box=[0, 0, 60, 20]), dict(page=3, box=[20, 0, 100, 20])]
    (tmp_path / '未翻译问题.jsonl').write_text('\n'.join(map(json.dumps, rows)), 'utf8')
    report = _report(paths, 1)
    assert report['pages_union_ge_5pct'] == 2 and report['pages_union_ge_10pct'] == 1
    assert report['total_untranslated_union_pages'] == 3
    assert report['reading_interruptions_total'] == 17 and report['fragmented_pages'] == 2
    assert [f['page'] for f in report['fails'] if f['rule'] == 'page-untranslated-union'] == [1, 3]
    assert report['fail_rules']['large-untranslated-area'] == 2


def test_union_partial_overlap_nested_and_disjoint_intervals():
    boxes = [(0, 0, 4, 4), (2, 2, 6, 6), (1, 1, 2, 2), (2, 7, 4, 8)]
    assert audit._rect_union_area(boxes) == 30
    assert audit._rect_union_area([]) == 0


@pytest.mark.parametrize('source,target,rule', [
    ('T/T_N', 'T/T', 'translated-formula-corrupted'),
    ('X/XY', 'X/X', 'translated-formula-corrupted'),
    ('X/X_Y', 'X/X', 'translated-formula-corrupted'),
    ('T/TN and T/TN', 'T/T and T/TN', 'translated-formula-corrupted'),
    ('T/T& and T/T&', 'T/T and T/TN', 'translated-formula-corrupted'),
    ('T/T&', 'T/T', None),
    ('3d4 4s2', '3d^44s2', 'translated-superscript-ambiguous'),
    ('x and y', 'x^23y', 'translated-superscript-ambiguous'),
    ('T/T_N and T/T', 'T/TN and T/T', None),
    ('T/T_N', 'T/T_N', None),
    ('X/X_Y', 'T/T', None),
    ('3d4 4s2', '3d^4 4s2', None),
    ('frequency', '10^12Hz', None),
])
def test_reverse_audit_reads_saved_panels(tmp_path, source, target, rule):
    with pdf.open() as a, pdf.open() as b:
        a.new_page(width=300, height=150).insert_text((20, 65), 'Fig. 2. ' + source)
        b.new_page(width=300, height=150).insert_text((20, 65), 'Plot ' + target)
        paths = _save_panels(tmp_path, a, b)
    report = _report(paths, int(bool(rule)))
    assert report['fail_rules'] == ({rule: 1} if rule else {})


@pytest.mark.parametrize('kind', ['image', 'hidden'])
@pytest.mark.parametrize('case', ['cross', 'erase', 'near', 'hidden_only', 'solid', 'specks'])
def test_scan_ink_requires_actual_rendered_contact(tmp_path, kind, case):
    with pdf.open() as raster, pdf.open() as a, pdf.open() as b:
        p = raster.new_page(width=300, height=150)
        y = 67 if case in ('near', 'specks') else 55
        p.draw_line((20, y), (230, y), width=1.5)
        if case == 'solid':
            p.draw_rect((20, 35, 230, 70), fill=(0, 0, 0))
        if case == 'specks':
            for x in range(30, 100, 3):
                p.draw_rect((x, 54, x+.45, 54.45), color=None, fill=(0, 0, 0))
        original = a.new_page(width=300, height=150)
        if kind == 'image':
            original.insert_image(original.rect, stream=p.get_pixmap(matrix=pdf.Matrix(3, 3)).tobytes())
        else:
            original.draw_line((20, y), (230, y), width=1.5)
            if case == 'specks':
                for x in range(30, 100, 3):
                    original.draw_rect((x, 54, x+.45, 54.45), color=None, fill=(0, 0, 0))
            if case == 'solid':
                original.draw_rect((20, 35, 230, 70), fill=(0, 0, 0))
            original.insert_text((20, 60), 'OCR original', render_mode=3)
        b.insert_pdf(a)
        page = b[0]
        if case == 'erase':
            page.draw_rect((15, 40, 240, 70), color=None, fill=(1, 1, 1))
        page.insert_text((30, 60), 'Translation', fontsize=18, fontname='tiro',
                         render_mode=3 if case == 'hidden_only' else 0)
        paths = _save_panels(tmp_path, a, b)
    _, findings = audit.inspect(*paths)
    hits = [f for f in findings if f['rule'] == 'scan-ink-collision']
    assert [h['severity'] for h in hits] == (['fail'] if case in ('cross', 'solid') else [])


def test_broken_scan_resource_is_reported_and_later_pages_are_checked(tmp_path, monkeypatch):
    with pdf.open() as a, pdf.open() as b:
        a.new_page().insert_text((20, 65), 'OCR', render_mode=3)
        b.new_page().insert_text((20, 65), 'Translation')
        a.new_page().insert_text((20, 65), 'Ratio T/TN')
        b.new_page().insert_text((20, 65), 'Ratio T/T')
        paths = _save_panels(tmp_path, a, b)

    def broken_copy(*args, **kwargs):
        raise RuntimeError('source object number out of range')
    monkeypatch.setattr(pdf.Document, 'insert_pdf', broken_copy)
    report = _report(paths, 1)
    assert report['hold_rules']['scan-ink-unverified'] == 1
    assert report['fail_rules']['translated-formula-corrupted'] == 1
