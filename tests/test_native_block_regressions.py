from types import SimpleNamespace as N
import pymupdf
from babeldoc.format.pdf.document_il import Box,Page,PdfCharacter,PdfParagraph,PdfParagraphComposition as Part,PdfSameStyleUnicodeCharacters as Run,PdfStyle
from linguafloat.document_native_blocks import join_dependent_clause,repair_linked_rows,reflow_captions,reflow_numbered
from linguafloat.document_references import unconfirmed_headings,_numbered_body_after_citations


def para(text,box,role='plain text'):
    style=PdfStyle(font_size=8)
    return PdfParagraph(unicode=text,box=Box(*box),layout_label=role,xobj_id=0,pdf_style=style,
        pdf_paragraph_composition=[Part(pdf_same_style_unicode_characters=Run(unicode=text,pdf_style=style))])


def test_same_caption_wrap_positive_and_other_column_negative():
    a=para('图 2 (a)',(10,48,40,56),'figure_caption');b=para('其余 (b)',(10,20,100,56),'figure_caption')
    region=[('caption',Box(10,20,100,56),[])];page=Page(pdf_paragraph=[a,b]);assert reflow_captions(page,region,set())
    assert page.pdf_paragraph[0].unicode==a.unicode+b.unicode
    b.box.x=52;page.pdf_paragraph=[a,b];assert not reflow_captions(page,region,set());assert page.pdf_paragraph==[a,b]


def test_linked_rows_do_not_invent_a_missing_glyph_or_split_a_formula():
    regions=[('linked',Box(0,0,100,20),[('Title',Box(0,10,100,20)),('Body with link',Box(0,0,100,10))])]
    page=Page(pdf_paragraph=[para(t,(1,1,4,5)) for t in ('Ti','tleB','ody')]);assert not repair_linked_rows(page,regions)


def test_fragmented_initial_uses_one_native_word_and_one_baseline():
    from linguafloat.document_native_blocks import reflow_split_tokens
    a=para('校准：J',(10,41,40,50)); dot=para('.',(40.3,42,42,50),'title'); b=para('P. 参与实验。',(10,12,102,50))
    dot.pdf_paragraph_composition=[Part(pdf_character=PdfCharacter(char_unicode='.',box=dot.box,pdf_style=dot.pdf_style))]
    ps=[a,dot,b]; frame=(10,41,102,50); word=('J.P.,',(35,41,48,50))
    for words,lines,blocked in [([], [frame], set()), ([word], [frame,frame], set()),
                                ([('J.S.',word[1])],[frame],set()),([word],[frame],{id(b)})]:
        page=Page(pdf_paragraph=ps.copy()); assert not reflow_split_tokens(page,words,lines,blocked)
        assert page.pdf_paragraph==ps
    page=Page(pdf_paragraph=ps.copy()); b.box.x=55
    assert not reflow_split_tokens(page,[word],[frame],set())  # neighboring column
    b.box.x=10
    assert reflow_split_tokens(page,[word],[frame],set())
    assert len(page.pdf_paragraph)==1 and page.pdf_paragraph[0].unicode=='校准：J.P. 参与实验。'


def test_mixed_script_backtrack_requires_actual_ink_at_two_positions():
    from linguafloat.document_layout_review import ink_conflicts
    with pymupdf.open() as doc:
        for x,baseline,expected in [(42,100,True),(102,100,False),(42,116,False)]:
            page=doc.new_page(); page.insert_text((32,100),'样本标识',fontname='china-s',fontsize=10)
            page.insert_text((78,100),'Q.',fontsize=10);page.insert_text((x,baseline),'A B',fontsize=10)
            assert bool(ink_conflicts(page,page.rect)[0])==expected


def test_split_token_reflow_leaves_decimal_and_different_style_untouched():
    from linguafloat.document_native_blocks import reflow_split_tokens
    for text,word,tail,point_size in [('读数为1','1.4','4 时测量。',8),
                                     ('浓度为1','1.4%','4% 时测量。',8),
                                     ('附注：J','J.P.','P. 参与实验。',5)]:
        a=para(text,(10,41,40,50)); b=para(tail,(10,12,102,50))
        dot=para('.',(40.3,42,42,50),'title')
        dot.pdf_paragraph_composition=[Part(pdf_character=PdfCharacter(
            char_unicode='.',box=dot.box,pdf_style=PdfStyle(font_size=point_size)))]
        parts=[a,dot,b]; page=Page(pdf_paragraph=parts.copy())
        assert not reflow_split_tokens(page,[(word,(35,41,48,50))],[(10,41,102,50)],set())
        assert page.pdf_paragraph==parts


def test_addresses_require_each_source_anchor_not_just_multiple_small_numbers():
    anchors=[(1,Box(0,10,3,14),Box(0,10,100,18)),(2,Box(0,2,3,6),Box(0,2,100,10))];ps=[para('标题',(0,17,55,23),'title')]+[para('正文',(0,2,34,10)) for _ in range(3)]
    page=Page(pdf_paragraph=ps.copy());assert not reflow_numbered(page,[('numbered',Box(0,0,100,24),anchors)],set(),{})
    assert page.pdf_paragraph==ps


def test_dependent_clause_only_with_paired_source_and_editable_target():
    a=para('响应表现出对温度的依赖性',(0,0,100,15));b=para('强度变化表明，存在耦合。',(0,60,100,75))
    assert not join_dependent_clause(a,b,'The response was temperature-dependent.','Changes were measured.')
    assert join_dependent_clause(a,b,'Data showed temperature-dependent','changes in intensity, indicating coupling.')
    assert a.unicode+b.unicode=='响应表现出依赖于温度的强度变化，这表明，存在耦合。'


def test_numbered_prose_between_citations_and_unconfirmed_heading():
    rows=[dict(text=t,horizontal=True) for t in ('1. Lee C. Thin films. J Phys. 2022;9:17.',
        '2. Shaw R. We deposited the raw data online.', '3. Lee C. Other films. J Phys. 2023;8:22.')]
    assert _numbered_body_after_citations(rows) is rows[1]
    with pymupdf.open() as d:
        d.new_page().insert_text((30,50),'References in the text')
        d.new_page().insert_text((30,50),'References\nhttps://doi.org/10.1234/one\nhttps://doi.org/10.1234/two')
        doubts=unconfirmed_headings(d,N(checkpoint=lambda:None));assert len(doubts)==1 and '第 2 页' in doubts[0]
