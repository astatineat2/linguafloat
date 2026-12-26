from types import SimpleNamespace as NS

import pytest
from babeldoc.format.pdf.document_il import Box, PdfCharacter, PdfFormula, PdfLine, PdfParagraphComposition as Part
from babeldoc.format.pdf.document_il.midend.styles_and_formulas import StylesAndFormulas
from linguafloat.document_formula_boundaries import formula_boundaries


def formula(text, x):
    box = Box(x, 10, x + 3, 15)
    glyph = PdfCharacter(char_unicode=text, box=box, formula_layout_id=7)
    return Part(pdf_formula=PdfFormula(line_id=0, box=box, pdf_character=[glyph]))


@pytest.mark.parametrize('separator', [' but not yet observed, with ', ' and ', ' where '])
def test_shared_layout_does_not_move_formula_across_prose(separator):
    a, b = formula('A', 5), formula('B', 65)
    prose = Part(pdf_line=PdfLine(pdf_character=[PdfCharacter(char_unicode=c) for c in separator]))
    para = NS(pdf_paragraph_composition=[a, prose, b]); page = NS(pdf_paragraph=[para])
    engine = object.__new__(StylesAndFormulas)
    engine.update_formula_data = lambda f: None
    with formula_boundaries():
        engine.merge_overlapping_formulas(page)
    assert para.pdf_paragraph_composition == [a, prose, b]


def test_adjacent_math_still_merges():
    a, b = formula('x', 5), formula('2', 8)
    para = NS(pdf_paragraph_composition=[a, b]); page = NS(pdf_paragraph=[para])
    engine = object.__new__(StylesAndFormulas)
    engine.update_formula_data = lambda f: None
    with formula_boundaries():
        engine.merge_overlapping_formulas(page)
    assert len(para.pdf_paragraph_composition) == 1
    assert [g.char_unicode for g in para.pdf_paragraph_composition[0].pdf_formula.pdf_character] == ['x', '2']


def test_space_between_distant_boxes_is_not_math_glue():
    a, b = formula('A', 5), formula('B', 105)
    space = Part(pdf_line=PdfLine(pdf_character=[PdfCharacter(char_unicode=' ')]))
    para = NS(pdf_paragraph_composition=[a, space, b])
    with formula_boundaries():
        object.__new__(StylesAndFormulas).merge_overlapping_formulas(NS(pdf_paragraph=[para]))
    assert para.pdf_paragraph_composition == [a, space, b]


@pytest.mark.parametrize('role,graphic,offset,change', [('plain text',False,12,True),('formula',False,12,False),('plain text',True,12,False),('plain text',False,4,False)])
def test_source_margin_continuation_is_not_a_stacked_formula(role,graphic,offset,change):
    from linguafloat.document_formula_boundaries import unfold_inline_wrap
    boxes=[Box(x,y,x+4,y+9) for x,y in [(192,32),(196,32),(0,32-offset),(4,32-offset)]]
    chars=[NS(box=b,visual_bbox=NS(box=b),char_unicode=c,vertical=False,xobj_id=1,pdf_style=NS(font_size=10)) for c,b in zip('A=xy',boxes)]
    f=NS(box=Box(0,20,200,41),pdf_curve=[1] if graphic else [],pdf_form=[],is_corner_mark=False,pdf_character=chars)
    u=NS(formular=f); para=NS(box=Box(0,0,200,100),vertical=False,layout_label=role)
    v=unfold_inline_wrap(u,para,10)
    assert (v is not u) == change
    if change:
        assert v.formular.box.x2-v.formular.box.x<20 and v.formular.pdf_character[-1].box.y==32
        assert f.pdf_character[-1].box.x==4 and [c.char_unicode for c in v.formular.pdf_character]==list('A=xy')


@pytest.mark.parametrize('text,wanted', [(',y', [',', 'y']), ('x,y', ['x', ',', 'y']), (',2', [',2'])])
def test_公式开头的逗号不丢失(text, wanted):
    glyphs = []
    for i, c in enumerate(text):
        box = Box(i*5, 10, i*5+4, 15)
        glyphs.append(PdfCharacter(char_unicode=c, box=box, visual_bbox=NS(box=box)))
    para = NS(pdf_paragraph_composition=[Part(pdf_formula=PdfFormula(line_id=0, box=Box(0, 10, 20, 15), pdf_character=glyphs))])
    engine = object.__new__(StylesAndFormulas)
    engine.update_formula_data = lambda f: None
    with formula_boundaries():
        engine.process_comma_formulas(NS(pdf_paragraph=[para]))
    parts = [(p.pdf_line or p.pdf_formula).pdf_character for p in para.pdf_paragraph_composition]
    assert [''.join(c.char_unicode for c in cs) for cs in parts] == wanted
