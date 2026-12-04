import pytest

from linguafloat.document_scientific import _formula_fragment_problem


@pytest.mark.parametrize('source,good,bad', [
    ('1%and2%and3%', '1%、2%和3%', '1%和3%'),
    ('1% versus3%', '1%对比3%', '1%对比2%'),
    ('1.5 and2.5 nm', '1.5和2.5 nm', '1.5和2.5 mm'),
    ('1,200 samples', '1200个样本', '120个样本'),
    ('x < 5 and y > 2', 'x < 5 且 y > 2', 'x < 9 且 y > 2'),
    ('p < 0.05', 'p 小于 0.05', 'p ≥ 0.05'),
    ('A: 1%; B: 3%', 'B 为 3%，A 为 1%', 'A 为 3%，B 为 1%'),
    ('1e−3 nm', '0.001 纳米', '0.001 毫米'),
    ('7 µm', '7 μm', '7 mm'),
    ('2 mW and 3 MW', '2毫瓦和3兆瓦', '2兆瓦和3毫瓦'),
    ('x < 5 and y > 2', 'x < 5 且 y > 2', 'x ≤ 5 且 y > 2'),
    ('revised 2 August 2026', '2026年8月2日修订', '2026年9月2日修订'),
    ('Grant No.61422072306', '项目编号：61422072306', '项目编号：61422072307'),
    ('7 mg/kg', '7 毫克/千克', '7 mg/g'),
    ('2 × 10⁻³ nm', '0.002 nm', '0.02 nm'),
    ('7 nm and 9 nm', '7 和 9 纳米', '7 和 9 毫米'),
    ('x < 5', '5 > x', '5 < x'),
    ('since the 1940 s', '始于20世纪40年代', '始于20世纪50年代'),
    ('8 categories; 8 benefits', '八类；八项益处', '八类；七项益处'),
    ('2 decades and $7.5 billion', '20年和75亿美元', '20年和7.5亿美元'),
    ('June 13,', '6月13日，', '7月13日，'),
    ('6-state model', '六状态模型', '七状态模型'),
    ('DX7 and DX8', 'DX8 和 DX7', 'DX7 和 TX8'),
    ("<style id='3'>DX7</style>for testing", "用于测试的<style id='3'>DX7</style>", "用于测试的<style id='3'>DX8</style>"),
    ('R < 5 and y > 2', 'R <5 且 y>2', 'R <9 且 y>2'),
])
def test_fragment_quantity_evidence(source,good,bad):
    assert not _formula_fragment_problem(source,good,[])
    assert _formula_fragment_problem(source,bad,[])


@pytest.mark.parametrize('source,target', [
    ('January 6, 2023', '2023\u5e741\u67086\u65e5'),
    ('Published August 2,2024; 7 nm', '2024\u5e748\u67082\u65e5\uff1b7 nm'),
    ('February 29, 2024', '29 February 2024'),
])
def test_complete_date_can_change_written_order(source, target):
    from linguafloat.document_quantities import assess
    assert assess(source, target) == ('', '')


@pytest.mark.parametrize('source,good,bad', [
    ('Dec. 2013', '2013 年 12 月', '2013 年 11 月'),
    ('May 10th 2018', '2018年5月10日', '2018年5月11日'),
    ('January 2020; 294 samples', '2020年1月；294个样本', '2020年1月；295个样本'),
    ('July 2020', '2020年7月', '2020年7月1日'),
    ('As ofJuly 2020, the count grew to 20 954', '截至2020年7月，增至20 954', '截至2020年7月，增至20 955'),
    ('The refJuly 2020 data has 7 samples', 'refJuly 2020的数据有7个样本', 'refJuly 2020的数据有8个样本'),
    ('September 2020', '2020年9月', '2021年9月'),
    ('April 2009', '2009年4月', '2009年5月'),
    ('29th Feb. 2024', '2024年2月29日', '2023年2月29日'),
    ('may 10 samples respond?', '是否有10个样本响应？', '是否有11个样本响应？'),
    ('Aug. 2020 cells measured', '测量了2020个细胞', '测量了2021个细胞'),
])
def test_calendar_precision_and_surrounding_evidence(source, good, bad):
    assert not _formula_fragment_problem(source, good, [])
    assert _formula_fragment_problem(source, bad, [])


@pytest.mark.parametrize('source,target', [
    ('January 6, 2023', '2023\u5e746\u67081\u65e5'),
    ('29 February 2024', '29 February 2023'),
    ('6 January 2023', '20230106'),
    ('January 6, 2023; 7 nm', '2023\u5e741\u67086\u65e5; 7 mm'),
    ('Dose 2 mg, model JAN2024', 'Dose 3 mg, model JAN2024'),
])
def test_complete_date_cannot_hide_changed_components_or_quantities(source, target):
    assert _formula_fragment_problem(source, target, [])


@pytest.mark.parametrize('source,good,bad', [
    ('3 times lower', '降至原来的三分之一', '降至原来的四分之一'),
    ('3 times lower', '降至原来的1/3', '增加到原来的三倍'),
    ('A: 1%; B: 3%', '两组分别为1%和3%', '两组分别为3%和1%'),
    ('A: 1%; B: 3%', 'B、A两组分别为3%和1%', 'B、A两组分别为1%和3%'),
    ('1,200 mg and 2.5 mg', '1200 毫克和2.5毫克', '1.2 毫克和2.5毫克'),
    ('1,200 mg and 2,5 mg', '1.2毫克和2.5毫克', '1200毫克和2.5毫克'),
    ('1,25 mg', '1.25 mg', '1 和 25 mg'),
])
def test_source_bound_conventions(source,good,bad):
    from linguafloat.document_quantities import assess
    assert assess(source,good)==('','')
    assert assess(source,bad)[0]


def test_ambiguous_decimal_stays_unresolved_without_source_evidence():
    from linguafloat.document_quantities import assess
    for source,target in [('1,200 mg','1.2 mg'),('1,200 mg','1200 mg')]:
        error, review = assess(source,target)
        assert review and not error
    assert assess('1,200 mg','12 mg')[0]


def test_joined_model_and_repeated_prose_noun_is_unresolved_not_a_numeric_change():
    from linguafloat.document_quantities import assess
    source = 'XK50column containing material (column dimensions 7 mm)'
    target = '含材料的XK50柱（柱规格7 mm）'
    error, review = assess(source, target)
    assert not error and review
    assert assess(source, target.replace('XK50', 'XK51'))[0]
    assert assess(source, target.replace('7 mm', '7 nm'))[0]
    assert assess('Use model XK50pro with a 7 mm opening.', target)[0]
    assert assess('XK50 column (7 mm)', 'XK50柱（7 mm）') == ('', '')


def test_contradictory_and_explicit_evidence():
    from linguafloat.document_quantities import assess, source_notation
    assert source_notation('1,200 mg', '2,5 mg', '0.2 mg') is None
    assert assess('3 times lower', '提高3倍')[0]
    assert assess('3 times higher', '降至原来的三分之一')[0]
    assert assess('not 3 times lower', '降至原来的三分之一')[0]
    assert assess('A: 1%; B: 3%', '先列B组、A组。两组分别为3%和1%')==('','')
    assert assess('A: 1%; B: 3%', '先列B组、A组。两组分别为1%和3%')[0]


def test_table_peer_notation_preserves_original_validation():
    from linguafloat.document_graphics import validate_graphic_fragment
    from linguafloat.document_core import DocumentError
    from linguafloat.document_quantities import source_notation
    for peer,good,bad in [('2,5 mg','1.2 mg','1200 mg'),('2.5 mg','1200 mg','1.2 mg')]:
        notation=source_notation('1,200 mg',peer)
        validate_graphic_fragment('1,200 mg',good,table_notation=notation)
        with pytest.raises(DocumentError):validate_graphic_fragment('1,200 mg',bad,table_notation=notation)
        with pytest.raises(DocumentError):validate_graphic_fragment('1,200 mg',good.replace('mg','kg'),table_notation=notation)
