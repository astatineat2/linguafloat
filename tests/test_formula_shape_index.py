from copy import deepcopy
from types import SimpleNamespace as NS

import pytest
from babeldoc.format.pdf.document_il import Box
from babeldoc.format.pdf.document_il.midend.styles_and_formulas import StylesAndFormulas as Stage
from linguafloat.document_formula_index import indexed_formula_shapes


def fixture():
    paras = []
    for scope in (None, 3, 4):
        formula = NS(box=Box(5, 5, 12, 12), pdf_curve=[], pdf_form=[])
        paras.append(NS(xobj_id=scope, pdf_paragraph_composition=[NS(pdf_formula=formula)]))
    def items(n):
        return [NS(index=i,xobj_id=i%5,box=Box(x, y, x+w, y+1)) for i in range(n)
                for x,y,w in [(i%19, i%17, int(i%11!=0))]]
    return NS(pdf_paragraph=paras,pdf_curve=items(515),pdf_form=items(23))


def test_original_and_indexed_assign_identical_curves_and_forms_in_order():
    page = fixture(); reference = deepcopy(page); checks = []
    stage = object.__new__(Stage)
    stage.collect_contained_elements(reference)
    with indexed_formula_shapes(lambda: checks.append(True)):
        stage.collect_contained_elements(page)
    assert checks and page == reference


def test_cancel_inside_dense_page_restores_engine():
    checks = []; page = fixture(); prior = deepcopy(page)
    def stop():
        checks.append(True)
        if len(checks)==2: raise InterruptedError
    original = Stage.collect_contained_elements
    with pytest.raises(InterruptedError), indexed_formula_shapes(stop):
        object.__new__(Stage).collect_contained_elements(page)
    assert Stage.collect_contained_elements is original
    assert page == prior


def test_cleanup_keeps_figure_and_table_lines_and_degenerate_curves_in_order():
    stage = object.__new__(Stage); stage.translation_config = NS()
    mixed = [Box(1,1,2,2), Box(4,4,5,5), Box(7,7,8,8), Box(9,9,9,9), None]
    page = NS(pdf_curve=[NS(index=i,box=mixed[i%5]) for i in range(520)],
              pdf_paragraph=[NS(pdf_paragraph_composition=[NS(pdf_line=NS(box=Box(0,0,10,10)))])],
              page_layout=[NS(class_name=k,box=b) for k,b in zip(('figure','table'),mixed[:2])])
    expected = deepcopy(page)
    stage.remove_non_formula_lines_from_paragraphs(expected)
    with indexed_formula_shapes(lambda: None):
        stage.remove_non_formula_lines_from_paragraphs(page)
    assert [x.index for x in page.pdf_curve] == [x.index for x in expected.pdf_curve] == [i for i in range(520) if i%5 != 2]
