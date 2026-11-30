import json
from contextlib import closing
from types import SimpleNamespace as NS

import pytest

from linguafloat.document_core import DocumentError, DocumentTranslator, JobControl, JobStore
from linguafloat.document_scientific import translate_formula_segments
from test_document_core import job_for
from test_formula_repair import formula_input


@pytest.mark.parametrize('offline', [False, True])
def test_rejected_text_survives_eviction_separately_from_successes(tmp_path, offline):
    job = job_for(tmp_path/'paper.pdf')
    job.relayout_only = offline
    invalid='开关比\n接近 2。'
    batch=json.dumps([{'id':0,'output':invalid},{'id':2,'output':'位于'}],ensure_ascii=False)
    with closing(JobStore(tmp_path/'jobs.sqlite3')) as store:
        client=NS(responses=NS(create=lambda **_:NS(output_text=batch)))
        tr=DocumentTranslator(job,'not-a-real-key',store,JobControl(),lambda _:None,client)
        tr.content_repairs=0;tr.location='原始第 10 页 · 段落 4'
        request=tr.request
        def prime(messages,**kw):
            if offline:store.put(tr.cache_key(messages),batch)
            return request(messages,**kw)
        tr.request=prime
        with pytest.raises(DocumentError):
            translate_formula_segments(formula_input('ratios approaching unity {v1} within {v2}'),tr)
        path=tr.rejection_evidence_path
        row,=map(json.loads,path.read_text('utf8').splitlines())
        assert row['candidate']==invalid and row['source']=='ratios approaching unity '
        assert row['origin']==('cache' if offline else 'provider') and row['request_id']=='R0001'
        assert row['fragment_id']==0 and row['location']==tr.location and '2×1' in row['difference']
        assert store.get(row['cache_key']) is None and '位于' not in path.read_text('utf8')
        assert job.job_id in path.name and 'not-a-real-key' not in path.read_text('utf8')
        assert not any(invalid in r[0] for r in store.db.execute('select details from request_events'))


def test_all_rejected_attempts_remain_after_success(tmp_path):
    initial = json.dumps([dict(id=0, output='1. 下层'), dict(id=2, output='2. 电阻降低了 3 倍。')])
    group = json.dumps([dict(id=0, output='下层'), dict(id=2, output='4. 电阻降低了 3 倍。')])
    direct = '5. 电阻降低了 3 倍。'
    masked = '6. 电阻降低了 [[Q0]] 倍。'
    answers = iter([initial, group, direct, masked, '的电阻降低了 [[Q0]] 倍。'])
    job = job_for(tmp_path/'paper.pdf')
    with closing(JobStore(tmp_path/'jobs.sqlite3')) as store:
        client = NS(responses=NS(create=lambda **_: NS(output_text=next(answers))))
        tr = DocumentTranslator(job, '', store, JobControl(), lambda _: None, client)
        original = formula_input('The lower layer {v1} showed 3 times lower resistance.')
        assert translate_formula_segments(original, tr) == '下层{v1}的电阻降低了 3 倍。'
        rows = list(map(json.loads, tr.rejection_evidence_path.read_text('utf8').splitlines()))
        assert [(r['request_id'], r['fragment_id']) for r in rows] == [
            ('R0001',0), ('R0001',2), ('R0002',2), ('R0003',2), ('R0004',2)]
        assert [r['candidate'] for r in rows] == ['1. 下层','2. 电阻降低了 3 倍。','4. 电阻降低了 3 倍。',direct,masked]
        assert rows[-1]['compared_candidate'] == '6. 电阻降低了 3 倍。'
        assert rows[-1]['sent_fragment'] == ' showed [[Q0]] times lower resistance.'
        assert '6×1' in rows[-1]['difference']


def test_good_batch_creates_no_evidence_file(tmp_path):
    job = job_for(tmp_path/'paper.pdf')
    good = json.dumps([dict(id=0, output='开关比接近 1'),dict(id=2, output='位于')])
    with closing(JobStore(tmp_path/'jobs.sqlite3')) as store:
        tr = DocumentTranslator(job, '', store, JobControl(), lambda _: None,
                                NS(responses=NS(create=lambda **_: NS(output_text=good))))
        assert '开关比接近 1' in translate_formula_segments(formula_input('ratios approaching unity {v1} within {v2}'), tr)
        assert not tr.rejection_evidence_path.exists()
