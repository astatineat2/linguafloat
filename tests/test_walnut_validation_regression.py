from types import SimpleNamespace as NS

import pytest

from linguafloat.document_context import scientific_quantities
from linguafloat.document_scientific import _formula_fragment_problem, translate_formula_segments


@pytest.mark.parametrize('source,output', [
    ('supplemented with 0.2% Try and reduced by 96.37%', '补充0.2%的Try，降低了96.37%'),
    ('at -6.83 and 2.0 MPa', '数值为−6.83，压力为2.0 MPa'),
    ('5.0% and 1e-3', '比例5.00％，数值0.001'),
])
def test_han_adjacency_does_not_hide_scientific_values(source, output):
    assert scientific_quantities(source) == scientific_quantities(output)
    assert not _formula_fragment_problem(source, output, [])


@pytest.mark.parametrize('output', ['比例0.3%', '比例2%', '比例−0.2%', '比例0.2', '比例0.2%与0.2%'])
def test_changed_scientific_values_still_rejected(output):
    assert _formula_fragment_problem('ratio 0.2%', output, [])


@pytest.mark.parametrize('connector', ['and', 'or', 'to'])
def test_glued_percentage_after_prose_connector(connector):
    source = f'values of 1% {connector}3%'
    assert scientific_quantities(source) == scientific_quantities('1% 3%')
    assert not _formula_fragment_problem(source, '其值为1%与3%', [])
    for wrong in ('1%与4%', '1%', '1%与3', '1%与3%和3%'):
        assert _formula_fragment_problem(source, wrong, [])


def test_glued_percentage_preserves_sign_and_identifier_boundaries():
    assert scientific_quantities('2% to−3.5％') == scientific_quantities('2% −3.5％')
    assert scientific_quantities('1% strand3% or DX7') == scientific_quantities('1%')


def test_style_only_recovery_translates_prose_without_changing_style_or_number():
    class Translator:
        retries = 0
        store = None
        location = 'local-test'
        def messages(self, text):
            return [{'role': 'system', 'content': ''}, {'role': 'user', 'content': text}]
        def request(self, messages, **kwargs):
            import json
            packet = json.loads(messages[-1]['content'])
            return json.dumps([dict(id=r['id'], output=r['input'].replace('Activation of ', '活化：'))
                               for r in packet['fragments']])
    source = "2.2. Activation of <style id='1'>L. plantarum</style>DX7"
    ti = NS(unicode=source, placeholders=[])
    result = translate_formula_segments(ti, Translator())
    assert result != source
    assert "<style id='1'>L. plantarum</style>" in result
    assert result.startswith('2.2.') and result.endswith('DX7')


def test_decimal_prefix_cannot_move_away_from_formula():
    from babeldoc.format.pdf.document_il.midend.il_translator import FormulaPlaceholder
    from linguafloat.document_scientific import check_formula_tokens
    source = "at 54.</style>{v1}<style id='2'>mL"
    ti = NS(unicode=source, placeholders=[FormulaPlaceholder(1, None, '{v1}', '')])
    assert check_formula_tokens(ti, "浓度54.</style>{v1}<style id='2'>mL")
    assert not check_formula_tokens(ti, "浓度54</style>{v1}<style id='2'>mL")
    assert not check_formula_tokens(ti, "浓度45.</style>{v1}<style id='2'>mL")


def test_percentage_fraction_joined_to_integer_in_formula():
    from babeldoc.format.pdf.document_il.midend.il_translator import FormulaPlaceholder
    from linguafloat.document_scientific import check_formula_tokens, restore_percentage_continuations
    formula = NS(y_offset=0, pdf_character=[NS(char_unicode=c) for c in 'h = 0.8%, 1'])
    tail = "<style id='23'>.</style>4%"
    ti = NS(unicode='{v1}'+tail, placeholders=[FormulaPlaceholder(1, formula, '{v1}', '')])
    assert restore_percentage_continuations(ti, '{v1}0'+tail) == ti.unicode
    assert check_formula_tokens(ti, ti.unicode)
    assert not check_formula_tokens(ti, '{v1}0'+tail)
    assert not check_formula_tokens(ti, '{v1}'+tail.replace('4%', '5%'))
    ti.unicode = '{v1} 0'+tail
    assert restore_percentage_continuations(ti, ti.unicode) == ti.unicode


def test_integer_recovery_does_not_change_reading_or_identifier_digits():
    assert _formula_fragment_problem('DX7 for 48 h at 517 nm', 'DX8培养48 h，在517 nm', [])
    assert not _formula_fragment_problem('DX7 for 48 h at 517 nm', 'DX7培养48 h，在517 nm', [])
