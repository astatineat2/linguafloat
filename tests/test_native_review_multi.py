import json
from types import SimpleNamespace as N

import pytest

from linguafloat.document_preflight import review_batch
from linguafloat import document_native_review as native


def test_layout_review_reports_independent_claims_with_exact_evidence():
    pair = dict(source='The treatment may increase uptake. A prior trial observed lower variance.',
                target='处理会增加吸收。方差更低。')
    issues = [dict(source_quote='may increase uptake', target_quote='会增加吸收', category='certainty'),
              dict(source_quote='A prior trial observed lower variance', target_quote='方差更低', category='attribution'),
              dict(source_quote='invented evidence', target_quote='方差更低', category='attribution')]
    answer = dict(id=1, status='fix', issues=issues)
    def reply(messages):
        assert 'complete corrected Chinese translation' not in messages[0]['content']
        return json.dumps([answer])
    result = review_batch([pair], reply, local_edits=True)[0]
    assert result['status'] == 'fix'
    assert result['issues'] == issues[:2]


def test_two_repairs_and_one_cross_formula_preserve_native_slot():
    a, b = '根据观察，界面会产生', '响应。变化较小。'
    runs=[(0,a),(2,b)]
    edits=[dict(parts=[dict(run=0,before='根据观察',after='据此前实验观察')], source_quote='a prior experiment'),
           dict(parts=[dict(run=0,before='会产生',after='可能产生'),dict(run=2,before='响应。',after='的响应。')],source_quote='may produce a response'),
           dict(parts=[dict(run=2,before='变化较小',after='变化明显')],source_quote='change was marked')]
    printed=a+' χ '+b
    plan, rejected=native.anchor_edits(edits,runs,printed,'In a prior experiment it may produce a response; the change was marked.')
    assert len(plan)==3 and rejected==[]
    assert native.apply_edits(printed,plan,'printed')=='据此前实验观察，界面可能产生 χ 的响应。变化明显。'
    p=N(box=N(x=0,y=0,x2=80,y2=10),vertical=False,layout_label='plain text',pdf_paragraph_composition=[N(pdf_same_style_unicode_characters=N(unicode=a)), N(pdf_same_style_unicode_characters=None), N(pdf_same_style_unicode_characters=N(unicode=b))])
    tr=N(job=N(post_review=True)); native.record_runs(tr,0,p);key=next(iter(tr._native_inventory));tr._native_plan={key:plan}
    middle=p.pdf_paragraph_composition[1]; native.record_runs(tr,0,p)
    assert p.pdf_paragraph_composition[1] is middle
    assert [p.pdf_paragraph_composition[i].pdf_same_style_unicode_characters.unicode for i in (0,2)]==['据此前实验观察，界面可能产生','的响应。变化明显。']


def test_conflicting_or_unsafe_edits_do_not_discard_unrelated_valid_edit():
    s='处理会增加吸收；处理会增加吸收。电压为 3 V。方差更低。'
    def edit(a,b,quote):return dict(before=a,after=b,source_quote=quote)
    edits=[edit('会增加吸收','可能增加吸收','may increase'),edit('电压为 3 V','电压为 5 V','3 V'),
           edit('方差更低','据报道方差更低','reported lower variance'),edit('方差更低','方差显著更低','lower variance'),
           edit('电压为','电压是','voltage was 3 V')]
    accepted, rejected=native.anchor_edits(edits,[(0,s)],s,'may increase; voltage was 3 V; reported lower variance')
    assert len(rejected)==4
    assert native.apply_edits(s,accepted,'printed')==s.replace('电压为','电压是')


def test_equivalent_verified_patches_do_not_erase_each_other():
    text='甲下载流子密度变化。'
    source='changes with carrier density'
    a=dict(before='甲下载流子',after='甲随载流子',source_quote=source)
    b=dict(before='甲下载流子密度',after='甲随载流子密度',source_quote=source)
    plan, rejected=native.anchor_edits([a,b],[(0,text)],text,source,trusted={native._edit_token(a),native._edit_token(b)})
    assert not rejected and len(plan)==1
    assert native.apply_edits(text,plan,'printed')=='甲随载流子密度变化。'


def test_independent_review_rejects_evidence_from_wrong_occurrence(monkeypatch):
    from linguafloat import document_preflight

    before='处理会增大，另一侧可能增大。此前认为出现反应。'
    source='Treatment may increase; an earlier trial observed the response.'
    one=dict(source_quote='Treatment may increase',before='会增大',after='可能增大',row={})
    two=dict(source_quote='an earlier trial observed the response',before='此前认为',after='此前观察到',row={})
    plan,bad=native.anchor_edits([one,two],[(0,before)],before,source)
    assert not bad
    answers=[dict(id=0,correct=True,source_quote=one['source_quote'],target_quotes=['另一侧可能增大'],reason='supported'),
             dict(id=1,correct=True,source_quote=two['source_quote'],target_quotes=['此前观察到出现反应'],reason='supported')]
    monkeypatch.setattr(document_preflight,'_ask',lambda *_:json.dumps(answers))
    actual=native.apply_edits(before,plan,'printed').replace('另一侧','\n另一侧')
    assert native.verify_edits(None,source,actual,plan,native.revised_spans(before,plan))==[plan[1]]


def test_distinct_issues_can_cite_same_original_words():
    row=dict(source_page=8,box=[10,10,30,20],claim=dict(source_quote='was reported to possibly change',target_quote='会改变',category='certainty'))
    other=dict(row,claim=dict(row['claim'],target_quote='改变',category='attribution'))
    assert native._claim_token(row)!=native._claim_token(other)


def test_anchored_claim_cannot_replace_an_unrelated_sentence():
    source='Treatment may increase uptake. A different team verified the controls.'
    before='处理会增加吸收。另一组核查了对照。'
    claim=dict(source_quote='may increase uptake',target_quote='会增加吸收',category='certainty')
    edit=dict(row=dict(claim=claim),source_quote=claim['source_quote'],before='核查了对照',after='可能核查了对照')
    plan,bad=native.anchor_edits([edit],[(0,before)],before,source)
    assert not plan and len(bad)==1


def test_new_conflict_cannot_erase_verified_cached_edit():
    source='The result may increase uptake. An earlier group reported an increase.'
    text='结果会增加吸收。'
    verified=dict(before='会增加吸收',after='可能增加吸收',source_quote='may increase uptake')
    conflict=dict(before='会增加',after='据报道会增加',source_quote='reported an increase')
    plan,bad=native.anchor_edits([conflict,verified],[(0,text)],text,source,trusted={native._edit_token(verified)})
    assert len(bad)==1 and native.apply_edits(text,plan,0)=='结果可能增加吸收。'


def test_coordinated_prose_deletion_requires_printed_join_and_keeps_native_glyph():
    source = 'The high temperature T of the sample suggests rapid heating.'
    printed = '检测到较高的 T 在样品中，这说明升温较快。'
    runs = [(0, '检测到较高的'), (2, '在样品中，这说明升温较快。')]
    quote = 'The high temperature T of the sample'
    parts = [dict(run=0, before='较高的', after=''),
             dict(run=2, before='在样品中', after='在样品中较高')]
    edit = dict(source_quote=quote, parts=parts, row={})
    plan, rejected = native.anchor_edits([edit], runs, printed, source)
    assert not rejected
    actual = native.apply_edits(printed, plan, 'printed')
    assert actual == '检测到 T 在样品中较高，这说明升温较快。'
    spans = native.revised_spans(printed, plan)
    verdict = dict(correct=True, source_quote=quote, reason='条件附着于正确对象',
                   target_quotes=['检测到 T', '在样品中较高'])
    assert native.verdict_covers(verdict, actual, plan[0], spans)
    assert not native.verdict_covers(dict(verdict, target_quotes=['T 在', '在样品中较高']), actual, plan[0], spans)
    assert not native.anchor_edits([dict(edit, parts=parts[:1])], runs, printed, source)[0]
    assert not native.anchor_edits([dict(edit, parts=[dict(parts[0], before='较高的 T'), parts[1]])],
                                   [(0, '检测到较高的 T'), runs[1]], printed, source)[0]
    assert not native.anchor_edits([edit], runs, printed+'另有较高的样品。', source)[0]


def test_verified_cache_migration_preserves_other_old_paragraphs():
    old={'same':{'source_quote':'old'},'missing':{'source_quote':'keep'}}
    new={'same':[dict(source_quote='new'),dict(source_quote='second')]}
    data={'native-proof-v1:digest':json.dumps(old),'native-proof-v2:digest':json.dumps(new)}
    assert native.verified_cache(N(get=data.get),'digest')=={**new,'missing':[old['missing']]}


def test_prior_revision_is_a_source_anchored_proposal_when_whole_document_changes():
    import sqlite3
    from contextlib import closing, nullcontext

    source='The treatment may improve yield.'
    text='处理会提高产量。'
    row=dict(source_page=1,pdf_page=1,source=source,box=[1,1,100,20],
             claim=dict(source_quote='may improve yield',target_quote='会提高产量',category='certainty'))
    edit=dict(source_quote=row['claim']['source_quote'],row=row,
              parts=[dict(run=0,before='会提高产量',after='可能提高产量')])
    inventory={'paragraph':(0,[1,1,100,20],[(0,text)])}
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('create table cache(key, value)')
        db.execute('insert into cache values(?,?)',('native-proof-v2:older',json.dumps({'paragraph':[edit]})))
        store=N(db=db,lock=nullcontext())
        valid=native.previous_candidates(store,inventory,[N(get_textbox=lambda _:source)])
        assert len(valid)==1 and valid[0]['parts']==edit['parts']
        assert not native.previous_candidates(store,inventory,[N(get_textbox=lambda _:'A different paragraph.')])
        migrated={'merged':(0,[1,1,100,20],[(2,text)])}
        migrated_source=[N(transformation_matrix=__import__('pymupdf').Matrix(1,1), get_textbox=lambda _:source)]
        moved=native.previous_candidates(store,migrated,migrated_source)
        assert len(moved)==1 and moved[0]['parts']==[dict(edit['parts'][0],run=2)]
        assert not native.previous_candidates(store,{**migrated,'ambiguous':migrated['merged']},migrated_source)
        assert not native.previous_candidates(store,{'far':(0,[1,80,100,120],[(2,text)])},migrated_source)


def test_quantity_check_uses_verified_paragraph_not_neighbor_in_pdf_crop():
    pair='The film was only about 10 nm thick and remained stable.'
    source='These results have been discussed [11, 29].\n'+pair
    baseline='薄膜厚度约为 10 nm，并保持稳定。'
    repaired='薄膜厚度仅约 10 nm，并保持稳定。'
    edits=[dict(row=dict(source=pair))]
    assert native.quantities_agree(source,baseline,repaired,edits)
    assert not native.quantities_agree(source,baseline,repaired.replace('10 nm','12 nm'),edits)
    assert not native.quantities_agree(source,baseline,repaired.replace('10 nm','10 mm'),edits)
    assert not native.quantities_agree(source,baseline,repaired,[dict(row=dict(source='invented 10 nm'))])


def test_verified_edit_resolves_only_old_claims_with_same_evidence():
    old = '表明热驱动了晶粒长大。另一处表明材料发生转变。'
    source = 'The results suggest thermally driven grain growth. Another point confirmed a phase transition.'
    plan, bad = native.anchor_edits([dict(before='表明热驱动了晶粒长大',after='提示可能发生热驱动的晶粒长大',
        source_quote='suggest thermally driven grain growth',row={})], [(0,old)], old, source)
    assert not bad
    actual = native.apply_edits(old,plan,'printed')
    issue=dict(source_page=2,box=[0,20,150,100],claim=dict(source_quote='suggest thermally driven grain growth',
        target_quote='表明热驱\n动了晶粒长大',category='certainty'))
    assert native.repaired_claim(issue, source, old, actual, plan)
    assert not native.repaired_claim(issue, source, old, old, plan)
    wrong = dict(issue,claim=dict(issue['claim'],source_quote='Another point confirmed a phase transition'))
    assert not native.repaired_claim(wrong, source, old, actual, plan)
    wrong = dict(issue,claim=dict(issue['claim'],target_quote='另一处表明材料发生转变'))
    assert not native.repaired_claim(wrong, source, old, actual, plan)


def test_old_omission_can_be_disposed_only_using_final_readback_of_its_repair(monkeypatch):
    from linguafloat import document_preflight

    source='The devices have been reported with a yield of 95%. A separate trial showed 93%.'
    old='例如，该器件的良率为 95%。另一项试验结果为 93%。'
    quote='The devices have been reported with a yield'
    edits,_=native.anchor_edits([dict(source_quote=quote,before='例如，该器件',after='例如，据报道该器件',row={})],[(0,old)],old,source)
    actual=native.apply_edits(old,edits,'printed')
    claim=dict(category='attribution',source_quote='have been reported with a yield of 95%',target_quote='良率为 95%')
    answer=dict(status='resolved',source_quote=claim['source_quote'],target_quote='据报道该器件的良率为 95%',reason='Original reported yield is attributed.')
    monkeypatch.setattr(document_preflight,'_ask',lambda *_:json.dumps(answer))
    assert native.review_repaired_claim(None,claim,source,old,actual,edits)==answer
    answer['target_quote']='另一项试验结果为 93%'
    assert not native.review_repaired_claim(None,claim,source,old,actual,edits)
    answer['target_quote']='据报道该器件的良率为 95%';answer['status']='unresolved'
    assert not native.review_repaired_claim(None,claim,source,old,actual,edits)
    assert not native.review_repaired_claim(None,dict(claim,source_quote='A separate trial showed 93%.'),source,old,actual,edits)


@pytest.mark.parametrize(('reject_second','late'),[(True,False),(False,False),(False,True),(True,True)])
def test_polish_publishes_only_verified_patches_and_replays_without_network(tmp_path,monkeypatch,reject_second,late):
    import pymupdf as pdf
    from linguafloat import document_pdf, document_preflight
    from linguafloat.document_core import DocumentJob
    from linguafloat.document_pdf import append_bilingual
    from linguafloat.document_postprocess import FOLDER
    from linguafloat.document_review import copy_key

    source=tmp_path/'original.pdf'
    original='Treatment may increase uptake; a pilot documented lower variance.'
    printed='处理会增加吸收；观察发现方差较低。'
    with pdf.open() as doc:
        page=doc.new_page(width=450,height=300)
        page.insert_text((30,80),original,fontsize=10)
        box=pdf.Rect(29,65,405,95)
        raw=tuple(box*~page.transformation_matrix)
        doc.save(source)

    mapping=[dict(source=0,start=0,count=1)]
    def render(folder,text):
        assets=folder/FOLDER
        assets.mkdir()
        (assets/'manifest.json').write_text(json.dumps(dict(pages=mapping,source_sha256='test')))
        mono,dual=folder/'mono.pdf',folder/'out.双语.pdf'
        with pdf.open(source) as src,pdf.open() as body,pdf.open() as paired:
            page=body.new_page(width=450,height=300)
            page.insert_text((30,80),text,fontsize=10,fontname='china-s')
            page.insert_text((30,160),'Untouched control',fontsize=10)
            page.insert_link(dict(kind=pdf.LINK_URI,uri='https://example.org',**{'from':pdf.Rect(30,145,100,164)}))
            append_bilingual(paired,src,0,body,'side_by_side')
            body.save(mono);paired.save(dual)
        return [mono,dual]

    claims=[dict(source_quote='may increase uptake',target_quote='会增加吸收',category='certainty'),
            dict(source_quote='a pilot documented lower variance',target_quote='观察发现方差较低',category='attribution')]
    issues=[dict(source_page=1,pdf_page=1,source=original,target=printed,box=[20,52,430,110],claim=c) for c in claims]
    cache={};tr=N(control=N(checkpoint=lambda:None),_native_inventory={'paragraph':(0,raw,[(0,printed)])},store=N(get=cache.get,put=cache.__setitem__))
    job=DocumentJob(str(source),str(tmp_path),{},pdf_mode='layout',review_images=False)
    change_counts=[]
    def layout(job,tr,folder,emit):
        assert job.relayout_only
        edits=tr._native_plan['paragraph'];change_counts.append(len(edits))
        return render(folder,native.apply_edits(printed,edits,0)),{}

    def ask(tr,messages):
        assert not job.relayout_only
        body=json.loads(messages[-1]['content'])
        if 'claims' in body:
            after={'certainty':'可能增加吸收','attribution':'预实验发现方差较低'}
            return json.dumps([dict(id=c['id'],source_quote=c['source_quote'],parts=[dict(run=0,before=c['target_quote'],after=after[c['category']])])
                for c in body['claims']])
        return json.dumps([dict(id=e['id'],correct=not reject_second or e['source_quote']==claims[0]['source_quote'],source_quote=e['source_quote'],
                                target_quotes=[p['after'] for p in e['parts']],reason='independent verdict') for e in body['edits']])

    def check(report_issues):
        return dict(repaired=[],ai=dict(issues=report_issues,unchecked_pages=[],reviewed=1,candidates=1),
                    local=dict(issues=[],layout_unchecked_pages=[]),visual=dict(state='offline'),partial=False)

    def readback(job,folder,outputs,tr,emit,*,repair=True):
        assert not repair
        with pdf.open(outputs[-1]) as doc:
            text=copy_key(doc[0].get_text())
            assert '可能增加吸收' in text
            assert 'Untouchedcontrol' in text
            if late and '观察发现方差较低' in text:
                # The final box and exact evidence come from the new PDF, after
                # the first edit in this same paragraph shifted its offsets.
                return check([dict(issues[1],target=printed.replace('会增加吸收','可能增加吸收'))])
            assert ('观察发现方差较低' if reject_second else '预实验发现方差较低') in text
        return check([])

    monkeypatch.setattr(document_pdf,'translate_layout_pdf',layout)
    monkeypatch.setattr(document_preflight,'_ask',ask)
    monkeypatch.setattr(document_preflight,'preflight',readback)
    live=tmp_path/'live';live.mkdir();paths=render(live,printed)
    result=native.polish(job,live,paths,tr,check(issues[:1] if late else issues),lambda _:None)
    expected=1 if reject_second else 2
    counts=([1,2,1] if reject_second else [1,2]) if late else ([2,1] if reject_second else [2])
    assert change_counts==counts
    assert [r['source_quote'] for r in result['repaired']]==[c['source_quote'] for c in claims[:expected]]
    if reject_second:
        assert result['partial'] and len(result['ai']['issues'])==1
        assert result['ai']['issues'][0]['claim']==issues[1]['claim'] and result['ai']['issues'][0]['repair_reason']
    else:
        assert not result['partial'] and not result['ai']['issues']

    job.relayout_only=True
    offline=tmp_path/'offline';offline.mkdir();replay=render(offline,printed)
    result=native.polish(job,offline,replay,tr,check([]),lambda _:None)
    assert change_counts==counts+[expected] and len(result['repaired'])==expected
    with pdf.open(paths[-1]) as a,pdf.open(replay[-1]) as b:
        assert a[0].get_text()==b[0].get_text() and a[0].get_pixmap().digest==b[0].get_pixmap().digest
        assert [link['uri'] for link in a[0].get_links()]==[link['uri'] for link in b[0].get_links()]
    if reject_second and not late:
        # A subsequent live check finds another issue in the cached paragraph.
        # Its existence must not be concealed by the already verified first edit.
        reject_second=False;job.relayout_only=False
        follow=tmp_path/'follow';follow.mkdir();follow_paths=render(follow,printed)
        result=native.polish(job,follow,follow_paths,tr,check([issues[1]]),lambda _:None)
        assert {r['source_quote'] for r in result['repaired']}=={c['source_quote'] for c in claims}
