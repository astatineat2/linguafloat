from linguafloat.document_proof_fragments import terminology, device_relation, trailing_condition


def test_affirmed_unity_owns_the_relevant_formula_not_any_dimensionless_value():
    from linguafloat.document_proof_fragments import affirmed_unity
    assert affirmed_unity('An ideal bridge yields k as unity, independent of gain.', 'k', ' 作为无量纲值，输出稳定。')==' 为一，输出稳定。'
    for src in ['It never yields k as unity.', 'An ideal circuit yields m as unity.', 'The device approaches unity.', 'If the amplifier yields k as unity, stop.']:
        assert affirmed_unity(src,'k','作为无量纲值。') is None


def test_source_controls_terminology_including_multiple_mentions():
    assert terminology('Optical spectroscopy and optical spectroscopy','光谱分析和光谱分析')=='光学光谱分析和光学光谱分析'
    assert terminology('optical spectroscopy and mass spectroscopy','光谱分析和光谱分析')=='光谱分析和光谱分析'
    assert terminology('polymorphic transition in ZnO','ZnO 的多晶型特性')=='ZnO 的多晶型转变'
    assert terminology('polymorphic properties','多晶型特性')=='多晶型特性'


def test_previous_semantic_plan_is_only_a_candidate_for_matching_source_and_runs(tmp_path):
    import json
    import pymupdf as pdf
    from linguafloat.document_core import JobStore
    from linguafloat.document_native_review import previous_candidates
    db=JobStore(tmp_path/'cache.db');inventory={'run-key':(0,(0,0,100,100),[(0,'电极发生反应。')])};source='The electrode reacts.'
    plan=dict(before='发生反应',after='参与反应',source_quote='electrode reacts',row=dict(source=source,box=[5,5,240,80],source_page=1,pdf_page=1,suggestion='test'))
    db.put('native-proof-v1:old',json.dumps({'run-key':plan}));
    try:
        with pdf.open() as doc:
            doc.new_page().insert_text((10,35),source)
            assert previous_candidates(db,inventory,doc)[0]['before']==plan['before']
            assert not previous_candidates(db,{'another':inventory['run-key']},doc)
            assert not previous_candidates(db,{'run-key':(0,(0,0,100,100),[(0,'发生反应且发生反应。')])},doc)
            db.put('native-proof-v1:different',json.dumps({'run-key':dict(plan,after='终止反应')}));assert not previous_candidates(db,inventory,doc)
        with pdf.open() as doc:
            doc.new_page().insert_text((10,35),'The electrode is inert.')
            assert not previous_candidates(db,inventory,doc)
    finally:db.close()


def test_relationship_requires_both_repeated_head_and_english_evidence():
    assert device_relation('diodes based on','例如，基于二极管的','材料的二极管')=='例如，基于'
    assert device_relation('films based on','基于二极管的','材料的二极管') is None
    assert device_relation('diodes based on','基于二极管的','材料的电极') is None


def test_condition_on_last_enumerated_value_not_on_whole_list():
    source='1.2 (V = 3), 1.1 (V = 2), and ≈ 1 at lower drain voltages.'
    assert trailing_condition(source,'变化很小，在较低的漏极电压下，开关比分别为 1.', '≈ 1')==('变化很小，开关比分别为 1.','在较低的漏极电压下')
    assert not trailing_condition('At lower drain voltages, the ratios are 1.2, 1.1 and ≈ 1.', '在较低的漏极电压下，开关比分别为 1.', '≈ 1')


def test_grouped_decimals_preserve_condition_on_the_final_quantity():
    from babeldoc.format.pdf.document_il import Box,PdfParagraph,PdfCharacter,PdfFormula,PdfParagraphComposition as Part,PdfSameStyleUnicodeCharacters as Run
    from linguafloat.document_proof_fragments import repair_fragments, native_text

    source='ratios of 4.62 (V = -7 V), 3.15 (V = -4 V), and ≈ 1 at lower drain voltages.'
    words=[(w,(20*i,0,20*i+18,12)) for i,w in enumerate(source.split())]
    def glyph(c,x):return PdfCharacter(char_unicode=c,box=Box(x,1,x+1,9),xobj_id=0)
    def formula(s,x):return Part(pdf_formula=PdfFormula(pdf_character=[glyph(c,x+i) for i,c in enumerate(s)],box=Box(x,1,x+len(s),9)))
    def run(text):return Part(pdf_same_style_unicode_characters=Run(unicode=text))
    p=PdfParagraph(box=Box(0,0,600,12),xobj_id=0,pdf_paragraph_composition=[run('采用'),formula('α-',2),
        run('相，得到在较低的漏极电压下，开关比分别为 4.'),formula('62 (V = -7',42),run(' V)、3.'),
        formula('15 (V = -4 V)',142),run(' 和'),formula(' ≈ 1',207),run('。')])
    glyphs=[glyph('4',40),glyph('.',41),glyph('3',140),glyph('.',141)]
    evidence=repair_fragments(p,words,glyphs)
    assert [d['kind'] for d in evidence]==['source_condition_scope','source_decimal_prefix','source_decimal_prefix']
    text=''.join(map(native_text,p.pdf_paragraph_composition))
    assert '开关比分别为 4.62 (V = -7 V)、3.15 (V = -4 V)，而在较低的漏极电压下为 ≈ 1' in text


def test_source_soft_hyphen_not_an_arithmetic_or_literal_dash():
    from babeldoc.format.pdf.document_il import Box, Page, PdfParagraph, PdfParagraphComposition as Part, PdfSameStyleUnicodeCharacters as Run, PdfStyle
    from linguafloat.document_native_blocks import reflow_native_stops
    style=PdfStyle(font_size=10)
    def para(s,coords):return PdfParagraph(unicode=s,box=Box(*coords),pdf_style=style,layout_label='plain text',pdf_paragraph_composition=[Part(pdf_same_style_unicode_characters=Run(unicode=s,pdf_style=style))])
    for mark,dx,barrier,expected in [('inter\xad',0,False,True),('inter-',0,False,False),('x−',0,False,False),('inter\xad',80,False,False),('inter\xad',0,True,False)]:
        a=para('它们相互作',(11,30,75,40));m=para('-',(75,33,79,35));b=para('用。',(10+dx,16,40+dx,26));page=Page(pdf_paragraph=[a,m,b]);words=[(mark,(55,30,79,41)),('acting',(10+dx,16,30+dx,26))]
        if barrier:page.pdf_paragraph.append(para('图注',(50,22,55,28)))
        assert bool(reflow_native_stops(page,words,[(10,30,79,41)],set()))==expected
        if expected:assert [p.unicode for p in page.pdf_paragraph]==['它们相互作用。']


def test_translation_variants_preserve_process_state_and_formula_delimiters():
    from linguafloat.document_proof_fragments import redundant_fabrication, nested_measurement_opener

    old='沉积态薄膜经处理。在未经退火的膜层上沉积。'
    source='The as-deposited films were treated. It was deposited on the as-deposited layer.'
    assert terminology(source,old)=='沉积态薄膜经处理。在沉积态的膜层上沉积。'
    assert terminology(source+' No annealing was applied.',old)==old
    assert terminology(source.replace('as-deposited layer','as-grown layer'),old)==old
    source='To measure transport, stacked structures of Au/δ-GaSe and Au/γ-GaSe were fabricated.'
    runs=['为测量输运，制备了以下堆叠结构：','GaSe 和','GaSe 制备完成。随后测量。']
    native=['Au/δ-','Au/γ-']
    assert redundant_fabrication(source,runs,native)=='GaSe。随后测量。'
    assert not redundant_fabrication(source+' Another structure was fabricated.',runs,native)
    assert not redundant_fabrication(source,runs,['Au/δ-','Pt/γ-'])
    source='A smaller Ec-Ef (~ 0.4 eV) than the control was measured.'
    assert nested_measurement_opener(source,'其能量差较小（',' Ec-Ef (~ 0','.4 eV），随后测量。')==('其能量差较小','.4 eV)，随后测量。')
    assert nested_measurement_opener(source,'样品具有',' Ec-Ef (~ 0','.4 eV），随后测量。')==('样品具有','.4 eV)，随后测量。')
    assert not nested_measurement_opener(source,'（这也说明样品具有',' Ec-Ef (~ 0','.4 eV），随后测量。')
    assert not nested_measurement_opener(source.replace('0.4','0.6'),'其能量差较小（',' Ec-Ef (~ 0','.4 eV），随后测量。')
    assert not nested_measurement_opener(source,'其能量差较小（',' Ec-Ef (~ 0','.4 eV）），随后测量。')


def test_doped_substrate_repair_requires_matching_clean_source_measurements():
    from types import SimpleNamespace as N
    from linguafloat.document_proof_fragments import native_text, repair_doped_resistivity, resistivity_witnesses

    words=lambda text:[(w,(i*10,0,i*10+9,10)) for i,w in enumerate(text.split())]
    def formula(text):
        return N(pdf_formula=N(pdf_character=[N(char_unicode=c) for c in text],pdf_curve=[],pdf_form=[]),pdf_same_style_unicode_characters=None)
    def run(text):
        return N(pdf_formula=None,pdf_same_style_unicode_characters=N(unicode=text))
    for sep in ('.','、'):
        parts=[run('在衬底'),formula(' (<0'),run(sep),formula('0 4Ωཥcm'),run('（p 型）'),formula(' 300 μm) '),run('上制备样品。')]
        p=N(box=N(x=0,y=0,x2=700,y2=11),pdf_paragraph_composition=parts)
        broken=words('conductivity report (<0.0 4Ωཥcm, p-type, 300 μm) substrate')
        valid=words('used a wafer (<0.04 Ω·cm, p-type, 300 μm) substrate');wrong=words('used a wafer (<0.04 Ω·cm, p-type, 350 μm) substrate')
        assert not repair_doped_resistivity(p,broken,resistivity_witnesses([valid]))
        assert not repair_doped_resistivity(p,broken,resistivity_witnesses([wrong,wrong]))
        assert not repair_doped_resistivity(p,broken,resistivity_witnesses([valid,valid,wrong]))
        assert repair_doped_resistivity(p,broken,resistivity_witnesses([valid,valid]))
        assert ''.join(map(native_text,parts))=='在衬底 (< 0.04 Ω·cm，p 型，300 μm) 上制备样品。'


def test_caption_definite_plural_retained_without_adding_a_count():
    from linguafloat.document_proof_fragments import caption_layer_scope

    source='(4) Etch the contacts on the GaAs layers.'
    target='（4）在 GaAs 层上刻蚀接触。'
    assert caption_layer_scope(source,target)=='（4）在这些 GaAs 层上刻蚀接触。'
    assert caption_layer_scope(source.replace('layers','layer'),target)==target
    assert caption_layer_scope(source,target.replace('GaAs','SiO2'))==target.replace('GaAs','SiO2')
    assert caption_layer_scope(source+' (5) Deposit metal on a GaAs layer.',target)==target
    assert caption_layer_scope(source,target.replace('在','在每个'))==target.replace('在','在每个')


def test_source_decimal_and_phase_require_single_word_owning_both_sides():
    from babeldoc.format.pdf.document_il import Box,PdfParagraph,PdfCharacter,PdfFormula,PdfParagraphComposition as Part,PdfSameStyleUnicodeCharacters as Run
    from linguafloat.document_proof_fragments import bind_native_pairs,native_text
    def glyph(c,x):return PdfCharacter(char_unicode=c,box=Box(x,1,x+1,9),xobj_id=0)
    def formula(s,x):return Part(pdf_formula=PdfFormula(pdf_character=[glyph(c,x+i) for i,c in enumerate(s)],box=Box(x,1,x+len(s),9)))
    for word,coords,dot_count,expected in [('1.75',(0,0,4,10),1,True),('1.75',(0,0,4,10),2,False),('1',(0,0,1,10),1,False),('175',(0,0,4,10),1,False)]:
        p=PdfParagraph(pdf_paragraph_composition=[formula('1',0),Part(pdf_same_style_unicode_characters=Run(unicode='.')),formula('75',2)],xobj_id=0)
        assert bool(bind_native_pairs(p,[(word,coords)],[glyph('.',1)]*dot_count))==expected
        assert ''.join(map(native_text,p.pdf_paragraph_composition))=='1.75'
    for words,expected in [([('δ-to-γ',(0,0,6,10))],True),([('δ-Ti',(0,0,3,10)),('γ',(4,0,6,10))],False)]:
        p=PdfParagraph(pdf_paragraph_composition=[formula('δ-',0),Part(pdf_same_style_unicode_characters=Run(unicode='相到')),formula('-γ',4)])
        assert bool(bind_native_pairs(p,words,[]))==expected
        assert ''.join(map(native_text,p.pdf_paragraph_composition))==('δ相到γ' if expected else 'δ-相到-γ')
