import pymupdf as pdf
import os
from pathlib import Path

import pytest

from linguafloat.document_review import inspect, review_semantics, segment_trace


INTRO = 'This opening sentence was already translated and should not be copied from the source.'
LINES = [
    'The study compared two groups of participants from separate sites.',
    'The investigators were careful to measure the outcome after treatment.',
    'The results showed an association but did not establish a causal link.',
]


def make_pair(tmp_path, *, target_lines=(), protected=False, relocated=False, trace=(), target_intro=True):
    with pdf.open() as source, pdf.open() as dual:
        page = source.new_page(width=520, height=500)
        for i, line in enumerate([INTRO, *LINES]):
            page.insert_text((40, 130 + 14*i), line, fontsize=10)
        assert len(page.get_text('blocks')) == 1
        sheet = dual.new_page(width=1060, height=526)
        sheet.insert_text((12, 17), 'Original 1 | Translation 1/1', fontsize=9)
        sheet.show_pdf_page(pdf.Rect(0, 26, 520, 526), source, 0)
        if target_intro:
            sheet.insert_text((580, 156), '\u7814\u7a76\u7ed3\u679c\u5df2\u7ffb\u8bd1', fontname='china-s', fontsize=10)
        offset = 75 if relocated else 0
        for i, line in enumerate(target_lines):
            sheet.insert_text((580, 170 + offset + 14*i), line, fontsize=10)
        source.save(tmp_path/'source.pdf')
        dual.save(tmp_path/'dual.pdf')
    return inspect(tmp_path/'source.pdf', tmp_path/'dual.pdf',
                   trace=trace,
                   protected={'0': [{'area_kind': 'table', 'box': [38, 134, 495, 182]}]} if protected else {})


def test_detects_retained_lines_inside_partly_translated_block_without_markers(tmp_path):
    report = make_pair(tmp_path, target_lines=LINES)
    hits = [row for row in report['issues'] if row['kind'] == 'retained']
    assert len(hits) == 1 and hits[0]['status'] == 'confirmed'
    assert hits[0]['source_page'] == hits[0]['pdf_page'] == 1
    assert LINES[-1] in hits[0]['source']


def test_protected_table_is_not_a_body_error(tmp_path):
    report = make_pair(tmp_path, target_lines=LINES, protected=True)
    assert not any(row['kind'] == 'retained' for row in report['issues'])


def test_reference_only_page_still_checks_overlapping_drawn_text(tmp_path):
    source, dual = tmp_path/'source.pdf', tmp_path/'dual.pdf'
    with pdf.open() as original, pdf.open() as result:
        page = original.new_page(width=520, height=500)
        page.insert_text((40, 130), '[1] Exact reference copy')
        sheet = result.new_page(width=1060, height=526)
        sheet.insert_text((12, 17), 'Original 1 | Translation 1/1')
        sheet.show_pdf_page(pdf.Rect(540, 26, 1060, 526), original, 0)
        sheet.insert_text((590, 157), 'Overlay at the same baseline')
        original.save(source)
        result.save(dual)
    report = inspect(source, dual, boundary={'page': 0, 'whole_pages': [0], 'page_boxes': {}})
    assert report['layout_checked_pages'] == [1]
    assert any(row['kind'] == 'layout-overlap' and row['pdf_page'] == 1 for row in report['issues'])


def test_target_offset_does_not_confirm_missing(tmp_path):
    report = make_pair(tmp_path, target_lines=LINES, relocated=True)
    assert not any(row['kind'] == 'missing' and row['status'] == 'confirmed' for row in report['issues'])


def test_ai_treats_model_findings_as_suspicions_and_rejects_fake_quotes():
    pair = dict(source_page=2, pdf_page=3, source='The trial did not prove an association.',
                target='The trial proved an association.', box=[0, 20, 300, 60])
    calls = []

    def review(messages):
        calls.append(messages)
        return ('''[{"id":1,"category":"negation","source_quote":"did not prove",
                  "target_quote":"proved an association","suggestion":"Preserve the negation."},
                 {"id":1,"category":"numbers","source_quote":"9999",
                  "target_quote":"association","suggestion":"fake"}]''', (12, 34, 46))

    result = review_semantics([pair], review)
    assert len(calls) == 1 and result['reviewed'] == 1
    assert len(result['issues']) == 1 and result['issues'][0]['status'] == 'suspected'
    assert result['input_tokens'] == 12 and result['output_tokens'] == 34


def test_ai_failure_preserves_unchecked_count_without_retry():
    def fail(_):
        raise RuntimeError('secret example')

    pair = dict(source_page=1, pdf_page=1, source='The result did not prove it.', target='Proved it.')
    result = review_semantics([pair], fail)
    assert result['requests'] == 1 and result['reviewed'] == 0
    assert result['unchecked'] == 1 and result['state'] == 'error'
    assert 'secret example' not in str(result)


def test_accepted_trace_distinguishes_lost_translation_from_missing_pair(tmp_path):
    accepted = '\u5df2\u9a8c\u6536\u7684\u8bd1\u6587\u5728\u6392\u7248\u540e\u6ca1\u6709\u51fa\u73b0\u5728\u6700\u7ec8\u6587\u4ef6\u4e2d'
    row = segment_trace(0, [40, 314, 470, 366], 'plain text', ' '.join(LINES), accepted, requested=True)
    assert row['state'] == 'accepted' and row['source_sha256']
    report = make_pair(tmp_path, target_lines=LINES, trace=[row])
    hit, = [i for i in report['issues'] if i['kind'] == 'retained']
    assert hit['segment_id'] == row['id'] and hit['phase'] == 'accepted_missing'


def test_no_marker_and_no_target_text_is_a_suspicion(tmp_path):
    hit, = [row for row in make_pair(tmp_path, target_intro=False)['issues'] if row['kind'] == 'missing']
    assert hit['status'] == 'suspected' and not hit.get('phase')


def test_frozen_full_pdfs_no_issue_sidecar_needed():
    root = Path(os.environ.get('LINGUAFLOAT_REVIEW_CORPUS', 'D:/翻译测试资料'))
    runs = root/'测试结果'/'20261125-第四批新论文盲扫'
    if not runs.is_dir():
        pytest.skip('Local frozen QA corpus unavailable')
    for job, prefix, expected in [('job-005', '32', {9, 10, 28}), ('job-006', '33', set())]:
        original = next((root/'生物').glob(f'{prefix}_*.pdf'))
        dual = next((runs/job).glob(f'{prefix}_*/*.双语.pdf'))
        report = inspect(original, dual)
        assert {item['source_page'] for item in report['issues'] if item['kind'] == 'retained'} == expected
