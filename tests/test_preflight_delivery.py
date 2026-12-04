import json
from types import SimpleNamespace

import pymupdf as pdf
import pytest

from linguafloat.document_core import DocumentJob
from linguafloat.document_preflight import review_enabled, review_batch


def test_review_default_applies_only_to_english_body_dual_pdfs():
    job = DocumentJob('source.pdf', '.', {})
    assert review_enabled(job)
    job.relayout_only = True
    assert review_enabled(job) and not job.review_images
    job.post_review = False
    assert not review_enabled(job)
    job.post_review = True
    job.workflow = 'graphics'
    assert not review_enabled(job)


def test_silent_or_unaddressed_pairs_are_not_counted_as_reviewed():
    pairs = [dict(source='The temperature did not change.', target='温度发生了变化。'),
             dict(source='The current was constant.', target='电流保持恒定。')]
    ask = lambda _: json.dumps([dict(id=1, status='fix', source_quote='did not change',
                                     target_quote='发生了变化', replacement='温度没有变化。')])
    result = review_batch(pairs, ask)
    assert result[0]['replacement'] == '温度没有变化。'
    assert result[1]['status'] == 'unchecked'
    assert all(x['status'] == 'unchecked' for x in review_batch(pairs, lambda _: '[]'))


def test_review_transport_failure_is_scoped_and_does_not_hide_later_evidence():
    from linguafloat.document_core import Cancelled, DocumentRequestError
    from linguafloat.document_preflight import ReviewAttempts

    def disconnected():
        raise DocumentRequestError('private details',details={'error_type':'APIConnectionError'})

    gate=ReviewAttempts()
    value,reason=gate.run(disconnected)
    assert value is None and reason and 'private' not in reason and not gate.stopped
    assert gate.run(lambda:'later page')==('later page','')
    for _ in range(3):
        gate.run(disconnected)
    assert gate.stopped
    gate=ReviewAttempts()
    with pytest.raises(Cancelled):
        gate.run(lambda: (_ for _ in ()).throw(Cancelled()))


def test_visual_continues_after_one_page_transport_failure(tmp_path,monkeypatch):
    from linguafloat.document_core import DocumentRequestError
    from linguafloat import document_preflight

    file=tmp_path/'pages.pdf'
    with pdf.open() as doc:
        for _ in range(3):doc.new_page(width=100,height=120)
        doc.save(file)
    job=DocumentJob(str(file),'.',{'api_mode':'responses'},review_images=True)
    count=0
    def ask(*_):
        nonlocal count
        count+=1
        if count==2:raise DocumentRequestError('disconnected',details={'error_type':'APIConnectionError'})
        return '{"readable":true,"issues":[]}'
    monkeypatch.setattr(document_preflight,'_ask',ask)
    rect=pdf.Rect(0,0,100,120)
    report=document_preflight._visual(job,SimpleNamespace(control=SimpleNamespace(checkpoint=lambda:None)),file,
                                     {n:[(n+1,0,0,rect)] for n in range(3)},dict(issues=[]),True)
    assert report['checked']==[1,3] and report['unchecked']==[2] and report['state']!='completed'


def test_missing_even_without_translator_inventory_and_offline_repair(tmp_path):
    from linguafloat.document_preflight import preflight
    from linguafloat.document_pdf import append_bilingual
    source=tmp_path/'original.pdf'; dual=tmp_path/'original.双语.pdf'; mono=tmp_path/'original.译文.pdf'
    lines=['The team did not find any change in the thermal behavior of the sample.',
           'The measurements were repeated after the material had reached a stable state.']
    target='研究团队没有发现样品的热行为发生变化。材料达到稳定状态后重复测量。'
    with pdf.open() as original, pdf.open() as body, pdf.open() as paired:
        pg=original.new_page(width=520,height=460)
        for i,text in enumerate(lines): pg.insert_text((30,110+14*i),text,fontsize=10)
        rect=pdf.Rect(pg.get_text('blocks')[0][:4]); raw_box=rect*~pg.transformation_matrix
        body.new_page(width=520,height=460).insert_text((30,280),'unchanged control')
        append_bilingual(paired,original,0,body,'side_by_side')
        original.save(source);body.save(mono);paired.save(dual)
    (tmp_path/'export-pages.json').write_text('[{"source":0,"start":0,"count":1}]')
    job=DocumentJob(str(source),str(tmp_path),{},workflow='body',pdf_mode='layout',relayout_only=True,chinese_font='simsun',latin_font='times')
    tr=SimpleNamespace(control=SimpleNamespace(checkpoint=lambda:None))
    baseline=preflight(job,tmp_path,[mono,dual],tr,lambda _:None)
    assert 'missing' in {r['kind'] for r in baseline['local']['issues']} and baseline['partial']
    tr._review_accepted={0:[(tuple(raw_box),target,'plain text')]}
    result=preflight(job,tmp_path,[mono,dual],tr,lambda _:None)
    assert len(result['repaired'])==1 and not result['local']['issues']
    for path in (mono,dual):
        with pdf.open(path) as doc:
            assert target in ''.join(doc[0].get_text().split())
            assert 'unchanged control' in doc[0].get_text()
    assert result['ai']['state']=='offline' and result['visual']['checked']==[]


def test_rejects_neighbor_or_link_in_edit_box(tmp_path):
    from linguafloat.document_repair_output import _panel_edit
    source=tmp_path/'control.pdf'
    with pdf.open() as doc:
        page=doc.new_page(); page.insert_text((50,100),'Original field');page.insert_link(dict(kind=pdf.LINK_URI,uri='https://example.org',**{'from':pdf.Rect(48,85,132,107)}));doc.save(source)
    before=source.read_bytes()
    assert _panel_edit(source,tmp_path/'edited.pdf',0,pdf.Rect(48,85,132,107),'Original field','译文',10,None) is None
    assert source.read_bytes()==before


def test_safe_overflow_inserts_real_continuation_without_moving_neighbor_text(tmp_path):
    from linguafloat.document_fonts import FitzFontResolver
    from linguafloat.document_pdf import append_bilingual
    from linguafloat.document_repair_output import _continued
    mono=tmp_path/'m.pdf'; dual=tmp_path/'d.pdf'
    job=DocumentJob('a.pdf','.',{})
    with pdf.open() as src, pdf.open() as body, pdf.open() as paired:
        pg=src.new_page(width=380,height=520); pg.insert_text((30,110),'Original long paragraph')
        pg=body.new_page(width=380,height=520); pg.insert_text((30,110),'Untranslated paragraph',fontsize=10)
        area=pdf.Rect(pg.get_text('blocks')[0][:4])+(-1,-3,1,3)
        pg.insert_text((30,150),'Following paragraph',fontsize=10)
        append_bilingual(paired,src,0,body,'side_by_side'); paired.save(dual);body.save(mono)
        long='这个段落需要单独排版，不能缩小字号或覆盖相邻段落。'*4
        rows=_continued(job,src,0,area,[(dual,0,(400,26,400,26)),(mono,0,(0,0,0,0))],long,'Untranslated paragraph',10,FitzFontResolver('simsun','times'),False,tmp_path)
        assert len(rows)==2
        with pdf.open(rows[0][0]) as result:
            assert 'Following paragraph' in result[0].get_text() and 'Translation 1/2' in result[0].get_text()
            assert 'Translation 2/2' in result[1].get_text() and long in ''.join(result[1].get_text().split())


def test_failed_staged_review_keeps_original_and_does_not_claim_pass(tmp_path,monkeypatch):
    import linguafloat.document_preflight as gate
    dual=tmp_path/'out.双语.pdf'; dual.write_bytes(b'unchanged')
    def broken(job,stage,outputs,*args):
        temp=stage/'edited.pdf'; temp.write_bytes(b'incomplete repair'); temp.replace(outputs[0]); raise ValueError('internal detail')
    monkeypatch.setattr(gate,'preflight',broken)
    result=gate.check_staged(DocumentJob('sample.pdf','.',{}),tmp_path,[dual],None,None)
    assert dual.read_bytes()==b'unchanged' and result['partial'] and result['ai']['state']=='error'


def test_review_hash_binds_final_compacted_delivery(tmp_path, monkeypatch):
    import hashlib
    import linguafloat.document_pdf as layout
    import linguafloat.document_preflight as gate

    dual = tmp_path / 'result.pdf'
    dual.write_bytes(b'before review')

    def repaired(job, stage, outputs, *args):
        edit = stage / 'edited.pdf'
        edit.write_bytes(b'repaired before compaction')
        edit.replace(outputs[0])
        return dict(repaired=[1], dual_sha256='hash before compaction')

    def compact(path):
        assert path.read_bytes() == b'repaired before compaction'
        assert dual.read_bytes() == b'before review'
        path.write_bytes(b'final delivery')

    monkeypatch.setattr(gate, 'preflight', repaired)
    monkeypatch.setattr(layout, 'compact_composed_pdf', compact)
    tr = SimpleNamespace(control=SimpleNamespace(checkpoint=lambda: None))
    job = DocumentJob('sample.pdf', '.', {}, pdf_mode='reading')
    result = gate.check_staged(job, tmp_path, [dual], tr, None)
    assert dual.read_bytes() == b'final delivery'
    assert result['dual_sha256'] == hashlib.sha256(dual.read_bytes()).hexdigest()


def test_proposed_fix_must_survive_validation_and_saved_pdf_readback(tmp_path):
    from linguafloat.document_pdf import append_bilingual
    from linguafloat.document_review import _sheets
    from linguafloat.document_repair_output import repair_candidates
    source=tmp_path/'source.pdf'; dual=tmp_path/'output.双语.pdf'; mono=tmp_path/'output.译文.pdf'
    original='The current did not increase after 3 cycles.'; old='电流经过3次循环后增大。'; corrected='电流经过3次循环后未增大。'
    with pdf.open() as a,pdf.open() as b,pdf.open() as d:
        pg=a.new_page(width=420,height=340); pg.insert_text((36,98),original,fontsize=10); box=pg.get_text('blocks')[0][:4]
        pg=b.new_page(width=420,height=340); pg.insert_text((36,98),old,fontname='china-s',fontsize=10); target_box=pg.get_text('blocks')[0][:4]
        pg.insert_text((36,190),'Independent control',fontsize=10); append_bilingual(d,a,0,b,'side_by_side');sheets=_sheets(a,d,[],'side_by_side')
        a.save(source); b.save(mono);d.save(dual)
    tr=SimpleNamespace(control=SimpleNamespace(checkpoint=lambda:None),request=lambda *a,**kw:json.dumps([dict(id=1,status='ok',source_quote='did not increase',target_quote='未增大')]))
    job=DocumentJob(str(source),'.',{},pdf_mode='layout',chinese_font='simsun',latin_font='times')
    row=dict(kind='semantic',source=original,target=old,source_page=1,box=box,target_box=target_box)
    def run(text):
        return repair_candidates(job,tmp_path,[mono,dual],tr,[dict(source=0,count=1,start=0)],sheets,{},dict(issues=[]),[(row,text)],True)
    assert not run(corrected.replace('3','8'))
    assert run(corrected)
    with pdf.open(dual) as doc:
        panel=doc[0].get_textbox(sheets[0][0][3]); assert corrected in ''.join(panel.split()) and 'Independent control' in panel


def test_visual_inspects_even_a_locally_clean_page_and_requires_permission(tmp_path):
    from linguafloat.document_preflight import _visual
    source=tmp_path/'blank.pdf'
    with pdf.open() as doc:
        page=doc.new_page(width=300,height=400);doc.save(source)
    job=DocumentJob(str(source),'.',{'api_mode':'responses'},review_images=True)
    calls=[]
    def request(messages,**kwargs):
        calls.append(messages)
        return json.dumps({'readable':False,'issues':[{'kind':'overlap','detail':'caption','box':[0,.1,.5,.2]}]})
    tr=SimpleNamespace(control=SimpleNamespace(checkpoint=lambda:None),request=request)
    local={'issues':[]}; sheets={0:[(1,1,1,pdf.Rect(0,0,300,400))]}
    assert _visual(job,tr,source,sheets,local,True)['checked']==[1]
    assert len(calls[0][1]['content'])==2 and local['issues'][0]['detector']=='visual'
    job.review_images=False
    assert not _visual(job,tr,source,sheets,local,True)['checked']
    job.review_images=True; job.relayout_only=True
    assert not _visual(job,tr,source,sheets,local,False)['checked'] and len(calls)==1


@pytest.mark.parametrize('duplicate', [False, True])
def test_reading_fix_requires_one_whole_block_and_preserves_neighbor(tmp_path, duplicate):
    from linguafloat.document_pdf import append_bilingual, render_text_pdf
    from linguafloat.document_review import _sheets, normalized
    from linguafloat.document_repair_output import repair_candidates

    source = tmp_path/'source.pdf'
    mono, dual = tmp_path/'note.译文.pdf', tmp_path/'note.双语.pdf'
    original = 'The instrument did not record an increase in current.'
    old, fixed, neighbor = '仪器记录到电流增加。', '仪器未记录到电流增加。', '温度保持恒定。'
    render_text_pdf('\n'.join([old, neighbor] + ([old] if duplicate else [])), mono, 1)
    mapping = [dict(source=0, start=0, count=1)]
    with pdf.open() as a, pdf.open(mono) as b, pdf.open() as d:
        page = a.new_page(); page.insert_text((40, 100), original)
        box = page.get_text('blocks')[0][:4]
        a.save(source); append_bilingual(d, a, 0, b, 'side_by_side'); d.save(dual)
        sheets = _sheets(a, d, mapping, 'side_by_side')
    before = [path.read_bytes() for path in (mono, dual)]
    row = dict(source_page=1, source=original, box=box, target=old+'\n'+neighbor,
               whole_target=old, context_only=True, kind='semantic')
    tr = SimpleNamespace(control=SimpleNamespace(checkpoint=lambda: None), request=lambda *a, **kw:
        json.dumps([dict(id=1, status='ok', source_quote='did not record', target_quote='未记录')]))
    job = DocumentJob(str(source), str(tmp_path), {}, pdf_mode='reading')
    repairs = repair_candidates(job, tmp_path, [mono, dual], tr, mapping, sheets, {}, {'issues': []}, [(row, fixed)], True)
    if duplicate:
        assert not repairs and [path.read_bytes() for path in (mono, dual)] == before
        return
    assert len(repairs) == 1
    for path in (mono, dual):
        with pdf.open(path) as doc:
            text = normalized(doc[0].get_text())
            assert fixed in text and old not in text and text.index(fixed) < text.index(neighbor)


def test_reading_anchor_may_use_complete_quote_but_not_partial_source():
    from linguafloat.document_preflight import reading_anchor
    row = dict(source='The observation was repeated. The measurement did not change.', target='标题\n重复了观察。测量结果发生了变化。\n独立的后续段落。')
    answer = dict(whole_target='', source_quote=row['source'], target_quote='重复了观察。测量结果发生了变化。')
    assert reading_anchor(row,answer) == answer['target_quote']
    assert not reading_anchor(row,dict(answer,source_quote='did not change'))
    assert not reading_anchor(row,dict(answer,whole_target='独立的后续段落。',source_quote='did not change'))


def test_reference_detail_locates_late_difference_without_excusing_changed_doi():
    from linguafloat.document_layout_review import reference_difference
    prefix='Earlier reference. '*42
    source=prefix+'Semicon\u00ad\nductors. DOI 10.123/a.'
    printed=source.replace('\u00ad','-')
    evidence,old,new=reference_difference(source,printed)
    assert '1 处' in evidence and 'U+00AD' in evidence and 'Semicon-' in new and 'Semicon\u00ad' in old
    assert '其余非空白字符一致' not in reference_difference(source,printed.replace('123','125'))[0]
    assert reference_difference(source,source.replace(' ','\n')) is None


def test_independent_disproof_requires_final_pdf_evidence_for_the_same_claim():
    from linguafloat.document_preflight import equivalent_claims

    claim=dict(category='quantity',source_quote='on the gold layers',target_quote='在金层上')
    actual='先在金层上形成电极，然后测量。'
    row=dict(source='Electrodes were formed on the gold layers.',claim=claim)
    other=dict(source=row['source'],claim=dict(claim,target_quote='然后测量'))
    response=dict(id=1,status='equivalent',source_quote=claim['source_quote'],target_quote='在金层上形成电极',reason='本句未指定层数，中文未改变数量。')
    def assess(replies):return equivalent_claims([row,other],actual,lambda _:json.dumps(replies))
    assert assess([response])==[(row,response)]
    assert not assess([response,response])
    assert not assess([dict(response,target_quote='先在银层上形成电极')])
    assert not assess([dict(response,id=2)])
    assert not assess([dict(response,status='unresolved')])
    assert not equivalent_claims([row],actual*2,lambda _:pytest.fail('ambiguous quote was submitted'))
