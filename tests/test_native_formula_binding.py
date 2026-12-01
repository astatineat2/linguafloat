from types import SimpleNamespace as N

import pytest

from linguafloat.document_formula_binding import bind_run


def test_bind_native_terms_only_with_unambiguous_evidence():
    assert bind_run('β-','β-GaSe','已有研究发现，GaSe表现稳定。',True)==('已有研究发现，','GaSe表现稳定。')
    assert bind_run('β-','β-GaSe','GaSe表现稳定。',True) is None
    assert bind_run('β-','β-GaSe','比较GaSe和GaSe',True) is None
    assert bind_run('β-','β-to-α','转变为',True) is None
    assert bind_run('⁻²','s⁻²','以 3 m/s 加速测量',False)==('以 3 m/s',' 加速测量')
    assert bind_run('⁻¹','min⁻¹','以 3 min 为间隔，重复 2 min 后',False) is None
    assert bind_run('⁻¹','min⁻¹','以 3 min 为间隔。另测压力',False) is None


def test_duplicate_and_geometrically_unrelated_model_anchors_are_not_edit_addresses():
    from pymupdf import Rect
    from linguafloat.document_preflight import locate_layout_block
    row=dict(source='At rest, the value is unity.',target='静息时该值无量纲。',box=[0,10,100,30]);answer=dict(source_quote=row['source'],target_quote='无量纲',whole_target=row['target'])
    g=[(Rect(0,12,100,25),row['target'])]
    assert locate_layout_block(row,answer,[g])[0]['target']==row['target']
    assert not locate_layout_block(row,answer,[g,g])[0]
    assert not locate_layout_block(row,answer,[[(Rect(220,12,350,25),row['target'])]])[0]


def test_phase_can_precede_or_follow_its_only_nearby_compound_but_not_cross_a_clause():
    from linguafloat.document_formula_binding import reverse_phase
    assert reverse_phase('δ-', 'δ-GaSe-based', '制备基于 GaSe 的背栅', '纳米级器件。') == ('制备基于 ', 'GaSe 的背栅')
    assert reverse_phase('δ-', 'δ-GaSe-based', '基于 GaSe 的背栅', '器件。另将 GaSe 加热。') == ('基于 ', 'GaSe 的背栅')
    assert reverse_phase('δ-', 'δ-GaSe-based', '制备基于 GaSe 的背栅', 'GaSe 器件。') is None
    assert reverse_phase('δ-', 'δ-GaSe-based', '先制备 GaSe。再测量', '器件。') is None
    assert reverse_phase('δ-', 'δ-GaSe/ZnO', '制备 GaSe 层', '器件。') is None


def test_scientific_prose_repair_preserves_identifiers_and_signs():
    from linguafloat.document_native_review import safe_phrase, guarded_prose
    assert safe_phrase('作为无量纲值','等于一')
    assert not safe_phrase('电压为−5 V','电压为5 V')
    assert not safe_phrase('系数为I₀','系数为I0')
    assert guarded_prose('作为无量纲值','为 1','the device yields n as unity')=='为一'
    assert guarded_prose('作为无量纲值','为 1','the coefficient is not unity') is None
    assert guarded_prose('作为无量纲值','为 1','the deviation from unity') is None


def test_only_proven_recurrent_blank_headers_are_restored():
    import pymupdf as pdf
    from linguafloat.document_running_header import recurring_headers,restore_headers
    with pdf.open() as src,pdf.open() as out:
        for _ in range(3):
            src.new_page().insert_text((42,36),'Example Journal (2019) 2:45',fontsize=9)
            out.new_page()
        rows=recurring_headers(src);assert len(rows)==3
        assert restore_headers(src,0,out[0],rows[0])==1
        assert 'Example Journal' in out[0].get_text()
        assert restore_headers(src,0,out[0],rows[0])==0
        out[1].draw_rect(pdf.Rect(42,30,60,34),fill=(0,0,0))
        assert restore_headers(src,1,out[1],rows[1])==0


def test_recurrent_page_header_requires_matching_metadata_and_numbers():
    import pymupdf as pdf
    from linguafloat.document_running_header import recurring_headers, verify_header

    with pdf.open() as source, pdf.open() as target:
        journal = 'Sample Journal (2020) 4:123'
        for i in range(1, 4):
            pg = source.new_page()
            pg.insert_text((30, 30), journal, fontsize=9)
            pg.insert_text((450, 30), f'Page {i} of 3', fontsize=9)
        pg = target.new_page()
        pg.insert_text((30, 30), journal, fontsize=9)
        pg.insert_text((450, 30), '第1页，共3页', fontname='china-s', fontsize=9)
        box = pdf.Rect(25, 17, 560, 35)
        header = 'Page 1 of 3\n' + journal
        assert verify_header(source[0], pg, pg.rect, box, header, recurring_headers(source)[0])
        assert not verify_header(source[0], pg, pg.rect, box, header.replace('1 of', '2 of'), recurring_headers(source)[0])
        assert not verify_header(source[0], pg, pg.rect, box, header + ' extra prose', recurring_headers(source)[0])
        assert not verify_header(source[0], pg, pg.rect, box, header, [])
        assert not verify_header(source[0], pg, pg.rect, box, header, [(box, journal.replace('123', '321'))])
        assert not verify_header(source[1], pg, pg.rect, box, header.replace('1 of', '2 of'), recurring_headers(source)[1])


def test_first_page_masthead_requires_exact_imprint_and_link():
    import pymupdf as pdf
    from linguafloat.document_running_header import verify_header

    title = 'Sample Journal'; doi = 'https://doi.org/10.1234/abc'
    journal = f'Tan et al. {title} (2020) 4:123'
    with pdf.open() as source, pdf.open() as target:
        sp=source.new_page(); pg=target.new_page()
        for p in (sp,pg):
            lines = [title,journal,doi] if p is sp else ['《样例期刊》','Tan 等，《样例期刊》 (2020) 4:123',doi]
            for y,text in zip((25,39,53),lines):
                p.insert_text((35,y),text,fontname='china-s' if p is pg else 'helv', fontsize=8)
        box=pdf.Rect(20,15,460,58);anchor=pdf.Rect(35,28,200,42);header='\n'.join((title,journal,doi))
        assert not verify_header(sp,pg,pg.rect,box,header,[(anchor,journal)])
        for doc,p in ((source,sp),(target,pg)):
            p.insert_link(dict(kind=pdf.LINK_URI,uri=doi,**{'from':p.search_for(doi)[0]}))
        sp=source.reload_page(sp); pg=target.reload_page(pg)
        assert verify_header(sp,pg,pg.rect,box,header,[(anchor,journal)])
        assert not verify_header(sp,pg,pg.rect,box,header.replace('4:123','4:124'),[(anchor,journal.replace('4:123','4:124'))])


def test_protected_punctuation_is_removed_only_with_matching_context():
    from linguafloat.document_formula_binding import bind_formulas

    def run(text):
        return N(pdf_formula=None, pdf_same_style_unicode_characters=N(unicode=text))

    for prefix, text, suffix, expected in [
        ('早有报道', ' [2, 4], ', '。另一项结果', (' [2, 4] ', '。另一项结果')),
        ('列出数值', ' [2, 4], ', '5 和 6', (' [2, 4], ', '5 和 6')),
        ('条件为（', ' x = 2) ', '），随后测量', (' x = 2 ', '），随后测量')),
        ('条件为(', ' x = 2) ', '），随后测量', (' x = 2) ', '，随后测量')),
        ('条件为（例如（', ' x = 2) ', '），随后测量', (' x = 2) ', '），随后测量')),
        ('条件为', ' x = 2) ', '），随后测量', (' x = 2) ', '），随后测量')),
    ]:
        glyphs = [N(char_unicode=c, box=N(x=i, y=10, x2=i+1, y2=20)) for i,c in enumerate(text)]
        f = N(pdf_character=glyphs, pdf_form=[], pdf_curve=[], box=N(x=0, y=10, x2=len(text), y2=20))
        after = run(suffix)
        p = N(pdf_paragraph_composition=[run(prefix), N(pdf_formula=f, pdf_same_style_unicode_characters=None), after])
        bind_formulas(p, [])
        assert (''.join(c.char_unicode for c in f.pdf_character), after.pdf_same_style_unicode_characters.unicode) == expected


@pytest.mark.parametrize('source,target,expected', [
    ('with a few layers (≈ 12 nm),', '仅在薄膜为几层时才出现响应', '仅在薄膜为几层| (≈ 12 nm)|时才出现响应|，随后分析'),
    ('with a short channel (≈ 12 nm),', '仅在薄膜为几层时才出现响应', '仅在薄膜为几层时才出现响应| (≈ 12 nm)|，随后分析'),
    ('with a few layers (≈ 12 nm),', '仅在薄膜为几层且另外几层同时沉积时出现响应', '仅在薄膜为几层且另外几层同时沉积时出现响应| (≈ 12 nm)|，随后分析'),
])
def test_parenthetical_measurement_keeps_its_sourced_layer_count(source, target, expected):
    from linguafloat.document_formula_binding import bind_formulas

    words = [(w, (i*20, 10, i*20+18, 20)) for i,w in enumerate(source.split())]
    x = next(b[0] for w,b in words if w.startswith('(≈'))
    formula = N(pdf_character=[N(char_unicode=c,box=N(x=x+i,y=11,x2=x+i+1,y2=18))
                                for i,c in enumerate(' (≈ 12 nm)')],
                pdf_form=[], pdf_curve=[], box=N(x=x,y=11,x2=x+10,y2=18))
    def run(t):
        return N(pdf_same_style_unicode_characters=N(unicode=t), pdf_formula=None)
    p = N(pdf_paragraph_composition=[run(target), N(pdf_formula=formula, pdf_same_style_unicode_characters=None), run('，随后分析')])
    bind_formulas(p, words)
    assert '|'.join(c.pdf_same_style_unicode_characters.unicode if c.pdf_same_style_unicode_characters else
                    ''.join(g.char_unicode for g in c.pdf_formula.pdf_character) for c in p.pdf_paragraph_composition) == expected


def test_bound_unit_reorders_only_duplicated_process_clause():
    from linguafloat.document_formula_binding import condition_after_unit

    text = '的速率升温至 500 °C 进行氧化在氧气持续流动的条件下进行，随后冷却。'
    assert condition_after_unit(text, ['under', 'continuous', 'oxygen', 'flow,']) == '的速率升温至 500 °C，在氧气持续流动的条件下进行氧化，随后冷却。'
    assert condition_after_unit(text, ['above', 'the', 'sample']) == text
    control = text.replace('进行氧化在', '开始氧化。随后在')
    assert condition_after_unit(control, ['under', 'continuous', 'oxygen', 'flow,']) == control


def test_reconstruct_formula_base_only_from_unique_source_definition_and_plot_pair():
    from linguafloat.document_proof_fragments import plot_base_evidence, restore_plot_bases

    definition = ('(κab)1/m=B(ab−F)', (20, 70, 120, 85))
    plot = ('where (?ab)1/2 and (?ab)2 were plotted against ab.', (15, 40, 155, 52))
    unrelated = ('where (?ab)1/2 and (?ab)2 were plotted against ac.', plot[1])
    control = ('(λab)1/m=C(ab−D)', (20, 62, 120, 69))
    assert not plot_base_evidence([plot])
    assert not plot_base_evidence([definition, unrelated])
    assert not plot_base_evidence([definition, control, plot])
    rows = plot_base_evidence([definition, plot]); assert len(rows) == 1
    def run(s):
        return N(pdf_formula=None,pdf_same_style_unicode_characters=N(unicode=s))
    def formula(s):
        return N(pdf_formula=N(pdf_form=[],pdf_curve=[],pdf_character=[N(char_unicode=c) for c in s]),pdf_same_style_unicode_characters=None)
    parts = [run('其中 (?'),formula('ab)1/2'),run('和 (?'),formula('ab)2'),run('分别对'),formula('ab'),run('作图。')]
    p = N(box=N(x=10,y=35,x2=165,y2=60),pdf_paragraph_composition=parts)
    assert restore_plot_bases(p,rows)
    assert parts[0].pdf_same_style_unicode_characters.unicode == '其中 (κ'
    assert parts[2].pdf_same_style_unicode_characters.unicode == '和 (κ'
    assert not restore_plot_bases(p,rows)
    parts[0].pdf_same_style_unicode_characters.unicode = '其中 (?'
    assert not restore_plot_bases(p,rows)  # never fix just one guessed occurrence


def test_local_prose_relation_repairs_require_explicit_source_ownership():
    from linguafloat.document_proof_fragments import demonstration_scope, terminology

    wording = '根据所得样品的反射光谱，估算系数'
    assert terminology('from the obtained reflectance spectra of the samples', wording) == '根据所得的样品反射光谱，估算系数'
    assert terminology('from the reflectance spectra of the obtained samples', wording) == wording
    clause = 'GaSe基FET在微米尺度下的工作特性（图'
    source = 'presenting the first demonstration of a δ-GaSe-based FET at the microscale (Fig. 2).'
    assert demonstration_scope(source, '由此首次展示了', 'δ-', clause) == 'GaSe基微米尺度FET（图'
    assert demonstration_scope(source.replace('of a', 'of the performance of a'), '由此首次展示了', 'δ-', clause) is None
    assert demonstration_scope(source, '过去展示了', 'δ-', clause) is None
    assert demonstration_scope(source, '由此首次展示了', 'β-', clause) is None


def test_split_decimal_between_prose_and_formula_uses_original_glyphs():
    from linguafloat.document_proof_fragments import bind_decimal_prefixes

    def glyph(c,x):
        return N(char_unicode=c,box=N(x=x,y=10,x2=x+1,y2=19),xobj_id=1)
    raw='67 × 10²';prefix=[glyph('4',0),glyph('.',1)];opened=[glyph('(',-1),*prefix]
    for word,known,expected in [('(4.67\u2009×\u200910²', opened, True),('4.68',prefix,False),('4.67',[glyph('4',-10),glyph('.',1)],False)]:
        run=N(unicode='测得开关比为（4.')
        formula=N(box=N(x=2,y=10,x2=2+len(raw),y2=19),pdf_curve=[],pdf_form=[],pdf_character=[glyph(c,2+i) for i,c in enumerate(raw)])
        p=N(xobj_id=1,pdf_paragraph_composition=[N(pdf_same_style_unicode_characters=run,pdf_formula=None),
                                                N(pdf_same_style_unicode_characters=None,pdf_formula=formula)])
        assert bool(bind_decimal_prefixes(p,[(word,(-1.1,10,20,20))],known))==expected
        assert run.unicode.endswith('为' if expected else '4.')
        assert ''.join(g.char_unicode for g in formula.pdf_character)==('(4.'+raw if expected else raw)
        if expected:assert formula.pdf_character[:3]==opened


def test_rate_condition_precedes_complete_process_not_just_final_action():
    from linguafloat.document_formula_binding import scoped_rate_condition

    split = ('随后，以 12 °C min', ' 的速率将样品升温至 400 °C 进行氧化')
    next_run = '在氧气持续流动的条件下进行，随后冷却。'
    line = ['at','a','heating','rate','of','12','°C','min⁻¹','under','continuous','oxygen','flow,']
    assert scoped_rate_condition(split,next_run,line,7) == (
        '随后，在氧气持续流动的条件下，以 12 °C min',
        ' 的速率将样品升温至 400 °C 进行氧化，随后冷却。')
    assert not scoped_rate_condition(split,next_run,line[:8]+['followed','by','oxygen','flow,'],7)
    assert not scoped_rate_condition(split,next_run,line[:5]+['13']+line[6:],7)
    assert not scoped_rate_condition(split,next_run.replace('条件下进行','条件下进行检测'),line,7)


def test_independent_review_counts_only_the_exact_change_not_the_paragraph():
    from linguafloat.document_native_review import verified_local_edit
    data=dict(source_quote='the coefficient is unity',after='等于一');actual='理想情况下，该系数等于一。另一种情况仍有疑点。'
    ok=dict(correct=True,source_quote='the coefficient is unity',target_quote='该系数等于一',reason='给出的值是一。')
    assert verified_local_edit(data,actual,ok)
    assert not verified_local_edit(data,actual,dict(ok,target_quote='另一种情况'))
    assert not verified_local_edit(data,actual,dict(ok,source_quote='the coefficient is unknown'))
    assert not verified_local_edit(data,actual,dict(ok,correct=False))


@pytest.mark.parametrize(('english', 'tail', 'expected'), [
    ('phase transition from δ- to γ-GaSe', '相。', ('δ', 'γ')),
    ('phase transition from δ- to γ-GaSe', 'GaSe。', ('δ-', 'γ-')),
    ('phase transition from δ-GaSe to γ-GaSe', '相。', ('δ-', 'γ-')),
    ('contributions from δ- to γ-GaSe', '相。', ('δ-', 'γ-')),
])
def test_elided_phase_hyphens_require_original_transition_and_two_chinese_phase_names(english, tail, expected):
    from linguafloat.document_formula_binding import bind_formulas

    words = [(text, (i * 30, 10, i * 30 + 24, 19)) for i, text in enumerate(english.split())]
    def formula(symbol):
        x = next(box[0] for word, box in words if word.startswith(symbol))
        glyphs = [N(char_unicode=c, box=N(x=x+i*4, y=10, x2=x+i*4+4, y2=19)) for i, c in enumerate(symbol)]
        return N(pdf_formula=N(pdf_character=glyphs, pdf_form=[], pdf_curve=[],
                               box=N(x=x, y=10, x2=x+8, y2=19)), pdf_same_style_unicode_characters=None)
    def run(text):
        return N(pdf_formula=None, pdf_same_style_unicode_characters=N(unicode=text))
    one, two = formula('δ-'), formula('γ-')
    p = N(pdf_paragraph_composition=[run('样品由'), one, run('相转变为'), two, run(tail)])
    changes = bind_formulas(p, words)
    assert tuple(''.join(c.char_unicode for c in f.pdf_formula.pdf_character) for f in (one, two)) == expected
    assert bool(changes) == (expected == ('δ', 'γ'))
    if changes:
        assert one.pdf_formula.box.x2 == one.pdf_formula.pdf_character[0].box.x2
