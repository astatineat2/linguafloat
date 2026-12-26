"""术语误译、残留英文、跨栏断词、假空格、化学式与括号边界、页码恢复。"""
from types import SimpleNamespace as NS

import pymupdf
import pytest
from babeldoc.format.pdf.document_il import Box, Page, PdfCharacter, PdfFormula, PdfLine, PdfParagraph, PdfStyle
from babeldoc.format.pdf.document_il import PdfParagraphComposition as Part

from linguafloat.document_geometry import drop_false_spaces
from linguafloat.document_layout import keep_chemical_units_together
from linguafloat.document_references import retain_pdf_tail
from linguafloat.document_richtext import lift_formulas_from_styles
from linguafloat.document_scientific import (anchor_lone_scripts, check_formula_tokens, composition_chars, join_bracketed_runs, join_function_calls, reattach_hats, release_blank_formulas,
                                             release_edge_brackets)
from linguafloat.document_split_words import apply_split_word, find_split_words
from linguafloat.document_terms import confused_term, term_problem, unify_terms


@pytest.mark.parametrize('source,wrong,right', [
    ('The discovery of altermagnetic materials is hard.', '反铁磁材料的发现很难。', '交错磁性材料的发现很难。'),
    ('only 148 al- termagnetic materials', '仅有 148 种反铁磁材料', '仅有 148 种交替磁性材料'),
    ('metals with a high Curie temperature', '高尼尔温度的金属', '高居里温度的金属'),
])
def test_成对概念译反会被拦住(source, wrong, right):
    assert confused_term(source, wrong)
    assert not confused_term(source, right)


@pytest.mark.parametrize('source,value', [
    ('Altermagnets differ from antiferromagnets.', '交错磁体不同于反铁磁体。'),
    ('Collinear antiferromagnets are common.', '共线反铁磁体很常见。'),
    ('This altermagnet is new, and it differs.', '该材料是新的，与之不同。'),
    ('Emerging altermagnetism and AFMs', 'Emerging altermagnetism 与反铁磁体'),
    ('a high Neel temperature', '高 Néel 温度'),
])
def test_正常译文不误报(source, value):
    assert not confused_term(source, value)


def test_术语统一写法():
    assert unify_terms('altermagnetic order', '交替磁性序') == '交错磁性序'
    assert unify_terms('the odd spin currents', '奇异自旋流与奇数自旋流') == '奇自旋流与奇自旋流'
    assert unify_terms('a strange spin current', '奇异自旋流') == '奇异自旋流'
    assert unify_terms('odd spin current and exotic matter', '奇自旋流与奇异物质') == '奇自旋流与奇异物质'


def test_残留英文要重译():
    source = 'We build the encoder module {v1} to construct the encoder module, whose link is given.'
    assert '残留' in term_problem(source, '我们构建编码器模块{v1}to construct the encoder module，其链接已给出。')
    assert not term_problem(source, '我们构建编码器模块{v1}，其链接已给出。')
    assert '残留' in term_problem('patterns. Al- though 161 materials', '模式。Al-尽管已有 161 种材料')
    assert not term_problem('an Al- based alloy', 'Al-基合金')
    assert 'et al' in term_problem('by Dudarev et al. [85]', 'Dudarev 等人提出的 et al. [85]')
    assert not term_problem('by Dudarev et al. [85]', 'Dudarev et al. [85] 提出')
    # 软件全名、拉丁短语照抄是正常的。
    assert not term_problem('using the Vienna ab initio simulation package', '采用 Vienna ab initio simulation package 计算')


def char(c, x, x2, y=0, font='body', size=10):
    box = Box(x, y, x2, y+size)
    return PdfCharacter(char_unicode=c, box=box, visual_bbox=NS(box=box), xobj_id=0, vertical=False, advance=x2-x,
                        pdf_style=PdfStyle(font_id=font, font_size=size))


def line(text, x=0, gap=0):
    result = []
    for c in text:
        result.append(char(c, x, x+5))
        x += 5+gap
    return result


def paragraph(*parts, text='', box=None, label='plain text', debug='p'):
    return PdfParagraph(box=box or Box(0, 0, 200, 20), unicode=text, pdf_paragraph_composition=list(parts),
                        pdf_style=PdfStyle(font_id='body', font_size=10), layout_label=label, debug_id=debug, vertical=False)


def text_of(p):
    return ''.join(c.char_unicode for part in p.pdf_paragraph_composition for c in composition_chars(part))


@pytest.mark.parametrize('gap,wanted', [(0, 'wil'), (.3, 'wil'), (1.4, 'w il'), (3, 'w il')])
def test_只删紧挨着的假空格(gap, wanted):
    glyphs = [char('w', 0, 7), char(' ', 7, 10), char('i', 7+gap, 9+gap), char('l', 9+gap, 11+gap)]
    p = paragraph(*[Part(pdf_line=PdfLine(box=c.box, pdf_character=[c])) for c in glyphs])
    drop_false_spaces(NS(pdf_paragraph=[p]))
    assert text_of(p) == wanted


def formula(chars):
    from linguafloat.document_geometry import union
    return Part(pdf_formula=PdfFormula(box=union([c.box for c in chars]), pdf_character=chars, x_offset=0, y_offset=0, x_advance=0))


def test_公式两端的正文括号还给正文():
    chars = [char('y', 0, 5, font='math'), char(' ', 5, 7), char('[', 7, 10)]
    p = paragraph(formula(chars))
    assert release_edge_brackets(p) == 1 and text_of(p) == 'y ['
    kept = [part.pdf_formula for part in p.pdf_paragraph_composition if part.pdf_formula]
    assert [''.join(c.char_unicode for c in f.pdf_character) for f in kept] == ['y']


@pytest.mark.parametrize('text,font', [('(x)', 'body'), ('[8]', 'body'), ('x)', 'math'), ('ab', 'body')])
def test_成对括号和数学字体括号不动(text, font):
    p = paragraph(formula([char(c, i*5, i*5+5, font=font if c in '()[]' else 'math') for i, c in enumerate(text)]))
    assert not release_edge_brackets(p) and len(p.pdf_paragraph_composition) == 1


def test_只有空白的公式不出错():
    p = paragraph(formula(line('  ')))
    assert not release_edge_brackets(p) and text_of(p) == '  '


@pytest.mark.parametrize('second,wanted', [('~', 1), ('=', 0), ('+', 0)])
def test_冠词还给正文而变量留在公式里(second, wanted):
    p = paragraph(formula([char('a', 0, 5), char(' ', 5, 7), char(second, 7, 12, font='math'), char('3', 12, 17)]))
    assert release_edge_brackets(p) == wanted


def test_同一括号内被逗号隔开的公式并成一个():
    p = paragraph(formula(line('C(1')), *[Part(pdf_character=c) for c in line(', ', 15)], formula(line('2)', 25)))
    assert join_bracketed_runs(p) == 1 and len(p.pdf_paragraph_composition) == 1 and text_of(p) == 'C(1, 2)'


def test_括号内有正文或跨行时不合并():
    prose = paragraph(formula(line('C(1')), *[Part(pdf_character=c) for c in line('or', 15)], formula(line('2)', 25)))
    lower = [char(c, 25+i*5, 30+i*5, y=-14) for i, c in enumerate('2)')]
    wrapped = paragraph(formula(line('C(1')), *[Part(pdf_character=c) for c in line(', ', 15)], formula(lower))
    assert not join_bracketed_runs(prose) and not join_bracketed_runs(wrapped)


def units(*values):
    return [NS(try_get_unicode=lambda v=v: v if isinstance(v, str) else None, can_break_line_cache=None,
               formular=None if isinstance(v, str) else NS(pdf_curve=[], pdf_form=[], pdf_character=[NS(char_unicode=c) for c in v[0]]))
            for v in values]


def test_化学式的文字和公式部分不拆行():
    row = units('材', '料', 'N', 'b', ('2FeB2',), '的')
    assert keep_chemical_units_together(row)
    assert [u.can_break_line_cache for u in row] == [None, None, False, False, False, None]
    for other in (units('图', 'S', ('2',)), units('A', 'I', ('x=2',)), units('第', ('22',))):
        assert not keep_chemical_units_together(other)


@pytest.mark.parametrize('parts', [('C', 'o', ('1/4',), 'T', 'a', 'S', 'e', ('2',)), ((' Co0.28',), 'N', 'b', 'S', 'e', ('2',)), ('C', 'o', ('x',), 'N', 'b', 'S', 'e', ('2',))])
def test_分数小数和变量下标的化学式也不拆行(parts):
    row = units('材', *parts, '的')
    assert keep_chemical_units_together(row)
    assert [u.can_break_line_cache for u in row] == [None]+[False]*len(parts)+[None]


def columns(left, right, more='', page_two=None):
    def body(text, x, y=0):
        return paragraph(text=text, box=Box(x, y, x+200, y+100))
    first = Page(page_number=0, pdf_paragraph=[body(left, 0)] + ([body(right, 220)] if right else []))
    second = Page(page_number=1, pdf_paragraph=[body(page_two, 0)] if page_two else [])
    if more:
        first.pdf_paragraph.append(paragraph(text=more, label='title', box=Box(0, 300, 200, 310)))
    return [first, second]


def split(pages):
    changes = {id(p): c for p, c in find_split_words(pages)}
    return [apply_split_word(NS(unicode=p.unicode), changes.get(id(p))).unicode for page in pages for p in page.pdf_paragraph]


def test_跨页和跨栏断词交给前一段():
    assert split(columns('cannot be directly com-', '', 'compared data', 'pared without additional information.'))[0] == 'cannot be directly compared'
    assert split(columns('cannot be directly com-', '', '', 'pared without additional information.'))[-1] == 'without additional information.'
    assert split(columns('scattering pro-', 'cesses since, unlike', 'processes'))[:2] == ['scattering processes', 'since, unlike']


def test_复合词保留连字符且普通结尾不动():
    assert split(columns('the spin-', 'orbit coupling is weak'))[0] == 'the spin-orbit'
    assert split(columns('the end.', 'pared text here')) == ['the end.', 'pared text here']
    assert split(columns('directly com-', 'Results are shown')) == ['directly com-', 'Results are shown']


@pytest.mark.parametrize('folio', ['246601-4', 'Page 4 of 18', '12'])
def test_参考文献右栏不切断页码(folio):
    with pymupdf.open() as source, pymupdf.open() as target:
        page = source.new_page(width=612, height=792)
        page.insert_text((288, 746), folio, fontsize=10)
        page.insert_text((330, 300), '[1] A. Author, Phys. Rev. 1, 2 (2000).', fontsize=8)
        target.insert_pdf(source)
        retain_pdf_tail(target[0], page, dict(boxes=[[306, 200, 612, 792]]))
        assert target[0].get_text().count(folio) == 1


@pytest.mark.parametrize('lower_top,joined', [(-8, True), (-5, False)])
def test_跨行公式下半行只有分数时也能接回(lower_top, joined):
    from linguafloat.document_formula_boundaries import unfold_inline_wrap
    chars = [char('M', 160, 168), char('(', 168, 172), char('1', 173, 176, y=4, size=7), char('2', 173, 176, y=-4, size=7), char(',', 178, 180),
             char('1', 0, 3, y=lower_top, size=7), char('2', 0, 3, y=-16, size=7)]
    f = formula(chars).pdf_formula
    unit = NS(formular=f, box_cache=1, height_cache=1, width_cache=1)
    result = unfold_inline_wrap(unit, paragraph(box=Box(0, -30, 190, 20)), 10)
    assert (result is not unit) == joined
    if joined:
        moved = result.formular.pdf_character
        assert [round(c.box.y) for c in moved[-2:]] == [4, -4] and moved[-1].box.x > 178
        assert result.formular.box.x2-result.formular.box.x < 40


@pytest.mark.parametrize('rule,joined', [((0, 3, -11), True), ((0, 60, -11), False), ((90, 93, -11), False)])
def test_跨行公式的分数线跟着数字移动(rule, joined):
    from linguafloat.document_formula_boundaries import unfold_inline_wrap
    chars = [char('M', 160, 168), char('(', 168, 172), char('1', 173, 176, y=4, size=7), char('2', 173, 176, y=-4, size=7), char(',', 178, 180),
             char('1', 0, 3, y=-8, size=7), char('2', 0, 3, y=-16, size=7)]
    f = formula(chars).pdf_formula
    x, x2, y = rule
    f.pdf_curve = [NS(box=Box(173, 1, 176, 1.4), relocation_transform=[]), NS(box=Box(x, y, x2, y+.4), relocation_transform=[])]
    unit = NS(formular=f, box_cache=1, height_cache=1, width_cache=1)
    result = unfold_inline_wrap(unit, paragraph(box=Box(0, -30, 190, 20)), 10)
    assert (result is not unit) == joined
    if joined:
        upper, lower = result.formular.pdf_curve
        digit = result.formular.pdf_character[-1]
        assert upper.box.x == 173 and not upper.relocation_transform
        assert lower.box.x == digit.box.x and lower.box.y == pytest.approx(1)
        assert f.pdf_curve[1].box.x == 0 and not f.pdf_curve[1].relocation_transform  # 原对象不改


def values(p):
    return [''.join(c.char_unicode for c in part.pdf_formula.pdf_character).strip() for part in p.pdf_paragraph_composition if part.pdf_formula]


def body(text, x):
    return [Part(pdf_character=c) for c in line(text, x)]


@pytest.mark.parametrize('glyphs,follow,wanted,words', [
    ([('T', 'math'), ('(', 'body'), ('i', 'body')], '.e., the', 'T', ()),        # (i.e. 被切开
    ([('x', 'math'), (',', 'body')], ' and so', 'x', ()),
    ([('~', 'math'), (' ', 'body'), ('a', 'body'), (' ', 'body')], 'single event', '~', ()),
    ([('A', 'body'), ('l', 'body'), ('-', 'body')], 'though it', None, ()),
    ([('c', 'body'), ('o', 'body'), ('m', 'body'), ('-', 'body')], 'pared to', None, {'compared'}),
])
def test_公式末尾误收的正文还给正文(glyphs, follow, wanted, words):
    chars = [char(c, i*5, i*5+5, font=font) for i, (c, font) in enumerate(glyphs)]
    p = paragraph(formula(chars), *body(follow, len(chars)*5))
    before = text_of(p)
    assert release_edge_brackets(p, frozenset(words)) == 1
    assert text_of(p) == before and values(p) == ([wanted] if wanted else [])


@pytest.mark.parametrize('glyphs,follow', [
    ([('F', 'body'), ('e', 'body'), ('-', 'body')], 'based alloy'),                # 元素符号加连字符
    ([('x', 'math'), (',', 'math')], ' and so'),                                   # 数学字体的逗号
    ([('x', 'math'), (',', 'body')], ' {}'),                                       # 后面不是正文
    ([('b', 'math'), ('=', 'math'), (' ', 'body'), ('a', 'body')], ' where it'),   # 等号后的变量 a
    ([('f', 'math'), ('(', 'math'), ('i', 'math')], ' and so'),
])
def test_公式自己的字符不外还(glyphs, follow):
    p = paragraph(formula([char(c, i*5, i*5+5, font=font) for i, (c, font) in enumerate(glyphs)]), *body(follow, len(glyphs)*5))
    assert not release_edge_brackets(p) and len(values(p)) == 1


def test_左括号按右括号的归属决定去留():
    def row(second):
        return paragraph(formula([char('(', 0, 5), char('E', 5, 10, font='math')]), *body(' at 80 K', 10), second)
    prose = row(Part(pdf_character=char(')', 60, 65)))
    owned = row(formula([char('x', 60, 65, font='math'), char(')', 65, 70, font='math')]))
    both = row(formula([char('x', 60, 65, font='math'), char(')', 65, 70)]))
    release_edge_brackets(prose)
    assert values(prose) == ['E'] and text_of(prose) == '(E at 80 K)'
    assert not release_edge_brackets(owned)
    assert release_edge_brackets(both) == 2 and values(both) == ['E', 'x']


def test_带帽字母按字母对齐基线():
    from linguafloat.document_scientific import normalize_formula_baseline
    f = formula([char('ˆ', 0, 5, y=2.5), char('A', 0, 7, font='math')]).pdf_formula
    normalize_formula_baseline(f, 10)
    assert f.y_offset == 0


def test_分离的帽子符号回到所压的字母上():
    hat = char('ˆ', 101, 106, y=2)
    p = paragraph(Part(pdf_character=hat), *body('is ', 80), Part(pdf_character=char('v', 101, 106, font='math')), *body(' speed', 106))
    assert reattach_hats(p) == 1 and values(p) == ['ˆv'] and text_of(p) == 'is ˆv speed'
    assert not reattach_hats(p)  # 再处理一次不变


@pytest.mark.parametrize('x,y', [(300, 2), (101, 40)])
def test_找不到所压字母的帽子符号不动(x, y):
    p = paragraph(Part(pdf_character=char('ˆ', x, x+5, y=y)), Part(pdf_character=char('v', 101, 106)))
    assert not reattach_hats(p) and text_of(p) == 'ˆv'


def test_帽子移走时跨栏空格一并去掉():
    p = paragraph(formula([char('ˆ', 0, 5, y=2), char(' ', 5, 200), char('j', 0, 5, font='math'), char('=', 6, 11, font='math'), char('ˆ', 200, 205, y=2)]),
                  *body(' or ', 180), formula([char('A', 199, 206, font='math')]))
    assert reattach_hats(p) == 2 and values(p) == ['ˆj=', 'ˆA']
    assert p.pdf_paragraph_composition[0].pdf_formula.box.x2 <= 11


def test_带分数线的公式也能并成一个():
    first, last = formula(line('C(1')), formula(line('2)', 25))
    first.pdf_formula.pdf_curve = [NS(box=Box(10, 4, 15, 4.4))]
    p = paragraph(first, *body(', ', 15), last)
    assert join_bracketed_runs(p) == 1 and len(p.pdf_paragraph_composition[0].pdf_formula.pdf_curve) == 1


def test_空白公式还给正文():
    p = paragraph(formula(line('  ')), *body('ab', 10))
    assert release_blank_formulas(p) == 1 and not values(p) and text_of(p) == '  ab'


def styled(source, slots=('{v3}',)):
    from babeldoc.format.pdf.document_il.midend.il_translator import FormulaPlaceholder, RichTextPlaceholder
    marks = [FormulaPlaceholder.__new__(FormulaPlaceholder) for _ in slots]
    for mark, slot in zip(marks, slots):
        mark.placeholder = slot
    rich = RichTextPlaceholder.__new__(RichTextPlaceholder)
    rich.left_placeholder, rich.right_placeholder = "<style id='4'>", '</style>'
    return NS(unicode=source, placeholders=[*marks, rich])


def test_写进文字标签的公式移到标签外():
    ti = styled("<style id='4'>. The structure of</style>{v3}is shown")
    assert lift_formulas_from_styles(ti, "<style id='4'>。{v3}的晶体结构</style>如图") == "。{v3}<style id='4'>的晶体结构</style>如图"
    for same in ("{v3}<style id='4'>的晶体结构</style>如图", "<style id='4'>{v3}</style>", "<style id='4'>甲</style>{v3}"):
        assert lift_formulas_from_styles(ti, same) == same
    inside = styled("<style id='4'>of {v3} type</style>")
    assert lift_formulas_from_styles(inside, "<style id='4'>{v3}型</style>") == "<style id='4'>{v3}型</style>"


def test_交变磁与奇对称统一而交变磁场不动():
    assert unify_terms('Altermagnetic NdB2C2', '交变磁性材料') == '交错磁性材料'
    assert unify_terms('altermagnet in an ac magnetic field', '交错磁体置于交变磁场中') == '交错磁体置于交变磁场中'
    assert unify_terms('the odd transverse spin currents', '奇对称横向自旋流') == '奇横向自旋流'
    assert unify_terms('odd function', '奇对称函数') == '奇对称函数'


def test_压在分界线上的链接和页边水印完整保留():
    with pymupdf.open() as source:
        page = source.new_page(width=612, height=792)
        page.insert_text((330, 300), '[1] A. Author, Phys. Rev. 1, 2 (2000).', fontsize=8)
        page.insert_text((595, 600), 'Downloaded from example', fontsize=8, rotate=90)
        for y, uri in ((296, 'https://example.org/cut'), (120, 'https://example.org/above')):
            page.insert_link(dict(kind=pymupdf.LINK_URI, uri=uri, **{'from': pymupdf.Rect(330, y, 400, y+10)}))
        data = source.tobytes()
    # 新插入的链接存盘重开后才读得到。
    with pymupdf.open(stream=data) as source, pymupdf.open(stream=data) as target:
        retain_pdf_tail(target[0], source[0], dict(boxes=[[306, 298, 612, 560]]))
        result = target.tobytes()
    with pymupdf.open(stream=result) as saved:
        assert sorted(l['uri'] for l in saved[0].get_links()) == ['https://example.org/above', 'https://example.org/cut']
        assert saved[0].get_text().count('Downloaded from example') == 1


def slots(source, **glyphs):
    from babeldoc.format.pdf.document_il.midend.il_translator import FormulaPlaceholder
    marks = []
    for name, text in glyphs.items():
        mark = FormulaPlaceholder.__new__(FormulaPlaceholder)
        mark.placeholder, mark.formula = '{'+name+'}', formula(line(text)).pdf_formula
        marks.append(mark)
    return NS(unicode=source, placeholders=marks)


def test_同一等式的两半之间不能插字():
    ti = slots('a pure spin current given by{v1}{v2}. Also', v1='K=', v2='-Bsin')
    assert not check_formula_tokens(ti, '由{v1}给出的纯自旋流{v2}。此外', reordered=True)
    assert check_formula_tokens(ti, '由{v1}{v2}给出的纯自旋流。此外', reordered=True)
    apart = slots('position along{v1}{v2}.', v1='x', v2='(y=0)')
    assert check_formula_tokens(apart, '沿{v1}方向的位置{v2}。', reordered=True)


def test_速率不能译成方向():
    ti = slots('electrons traveling initially{v1}.', v1='~1000 km/s')
    assert not check_formula_tokens(ti, '电子最初沿{v1}运动。')
    assert check_formula_tokens(ti, '电子最初以{v1}的速率运动。')
    assert check_formula_tokens(slots('moving along{v1}.', v1='x'), '沿{v1}运动。')


@pytest.mark.parametrize('lead,released', [('For Figs. 3(c) and', 1), ('we find that', 0)])
def test_图号与后面的变量分开(lead, released):
    chars = [char(c, 100+i*5, 105+i*5) for i, c in enumerate(' 3(d) ')] + [char('φ', 130, 135, font='math')]
    p = paragraph(*body(lead, 0), formula(chars), *body(' is chosen', 135))
    assert release_edge_brackets(p) == released and values(p) == (['φ'] if released else ['3(d) φ'])


def test_跨行公式接回后基线不抬高():
    from linguafloat.document_formula_boundaries import unfold_inline_wrap
    chars = [char('>', 170, 174), char('=', 176, 184), char('<', 0, 4, y=-12), char('n', 4, 10, y=-12)]
    for c in chars:
        c.visual_bbox = NS(box=Box(c.box.x, c.box.y-2.5, c.box.x2, c.box.y2))
    unit = NS(formular=formula(chars).pdf_formula, box_cache=1, height_cache=1, width_cache=1)
    result = unfold_inline_wrap(unit, paragraph(box=Box(0, -30, 190, 20)), 10).formular
    assert result.y_offset == pytest.approx(-2.5) and result.pdf_character[0].box.y-result.box.y+result.y_offset == pytest.approx(0)


def test_断词后的标点随整词交给前一段():
    assert split(columns('comprises four main compo-', 'nents: crystal data', 'components')) == [
        'comprises four main components:', 'crystal data', 'components']
    # 小数、文件名里的点不是断词后的标点。
    assert split(columns('the file na-', 'me.cif is read', 'name'))[1] == '.cif is read'


@pytest.mark.parametrize('mark,follow,released', [
    ('∼', ' a single event', 1), ('∼', 'Gaussian shape', 1), ('∼', '10 nm', 0), ('=', ' a single event', 0), ('∼', ' x of', 0)])
def test_修饰单词的约等号还给正文(mark, follow, released):
    p = paragraph(*body('that ', 0), formula([char(mark, 30, 37, font='math')]), *body(follow, 40))
    assert release_blank_formulas(p) == released and text_of(p) == 'that '+mark+follow


def broken_bracket(second_y):
    """“M(1/2, | 1/2)”：括号在栏边换行，右括号留在正文里。"""
    upper = [char('M', 160, 168), char('(', 168, 172), char('1', 173, 176, y=4, size=7), char('2', 173, 176, y=-4, size=7), char(',', 178, 180)]
    lower = [char('1', 0, 3, y=second_y+4, size=7), char('2', 0, 3, y=second_y-4, size=7)]
    return paragraph(formula(upper+lower), Part(pdf_character=char(')', 5, 9, y=second_y)), *[Part(pdf_character=c) for c in [char('a', 14, 19, y=second_y)]],
                     box=Box(0, -30, 190, 20))


def test_跨行公式把落在外面的右括号接回来():
    p = broken_bracket(-12)
    assert join_bracketed_runs(p) == 1 and values(p) == ['M(12,12)'] and text_of(p) == 'M(12,12)a'
    # 行距不像相邻两行时排版接不回一行，保持原样。
    assert not join_bracketed_runs(broken_bracket(-60))


def imprint_pages(headers, body_top=120):
    doc = pymupdf.open()
    for rows in headers:
        page = doc.new_page(width=600, height=780)
        for x, y, text in rows:
            page.insert_text((x, y), text, fontsize=8)
        page.insert_text((60, body_top), 'Body text of 2025 begins here.', fontsize=10)
    return doc


def test_逐页重复的刊名页眉保留原文():
    from linguafloat.document_running_header import recurring_imprints
    with imprint_pages([[(240, 40, 'Natl Sci Rev, 2025, Vol. 12')]]*3) as doc:
        assert [[t for _, t in recurring_imprints(doc)[n]] for n in range(3)] == [['Natl Sci Rev, 2025, Vol. 12']]*3
    with imprint_pages([[(480, 30, 'week ending'), (480, 38, '23 JUNE 2006')]]*3) as doc:
        assert recurring_imprints(doc)[0][0][1] == 'week ending 23 JUNE 2006'


def test_不重复或连着正文的页眉不保留():
    from linguafloat.document_running_header import recurring_imprints
    with imprint_pages([[(240, 40, f'Section {n} of the 2025 report')] for n in range(3)]) as doc:
        assert not recurring_imprints(doc)
    with imprint_pages([[(240, 40, 'Natl Sci Rev, 2025, Vol. 12')]]*2) as doc:
        assert not recurring_imprints(doc)
    with imprint_pages([[(60, 40+9*n, 'Repeated paragraph line 2025') for n in range(5)]]*3) as doc:
        assert not recurring_imprints(doc)


@pytest.mark.parametrize('glyph', ['∼', '(cid:2)'])
def test_修饰单词的约等号不能孤零零接标点(glyph):
    ti = slots('one can expect that{v1} a single event contributes.', v1='x')
    ti.placeholders[0].formula.pdf_character[0].char_unicode = glyph
    assert not check_formula_tokens(ti, '可以预期{v1}，单次事件就有贡献。')
    assert check_formula_tokens(ti, '可以预期，{v1}单次事件就有贡献。')


def test_普通变量后面可以接标点():
    assert check_formula_tokens(slots('for{v1} a single event contributes.', v1='x'), '对于{v1}，单次事件就有贡献。')


def test_移走页眉后其余段落编号不变():
    from linguafloat.document_running_header import numbered_paragraphs
    number = lambda rows, removed: [n for n, _ in numbered_paragraphs(rows, removed, lambda p: p)]
    assert number(['b', 'c'], [{'b', 'c'}]) == [2, 3]
    assert number(['a', 'c'], [{'c'}]) == [1, 3]
    assert number(['a', 'b'], [set()]) == [1, 2] == number(['a', 'b'], [])
    # 两个相邻的页眉都移走。
    assert number(['c'], [{'b', 'c'}, {'c'}]) == [3]


@pytest.mark.parametrize('text,follow,wanted', [
    (' a Pt ', 'host are', 'Pt'), ('a 1-', 'thick layer', '1-'),
    (' Ni [001], (b) ', 'intrinsic part', 'Ni [001]'), ('[001], b) ', 'intrinsic part', '[001]'),
    (' a 2e', 'signal', '2e'),
])
def test_冠词和分图标号从正文字体的公式里还给正文(text, follow, wanted):
    p = paragraph(formula([char(c, i*5, i*5+5) for i, c in enumerate(text)]), *body(follow, len(text)*5))
    before = text_of(p)
    assert release_edge_brackets(p) == 1
    assert text_of(p) == before and [v.strip() for v in values(p)] == [wanted]


@pytest.mark.parametrize('text,font,follow', [
    ('a Pt ', 'math', 'host are'),          # 数学字体的 a 是变量
    ('a = 1-', 'body', 'thick layer'),      # 等式里的 a
    ('f, (b) ', 'body', ' {}'),             # 后面不是正文
    ('x(b) ', 'body', 'where it'),          # 函数写法
    ('f(x, y) ', 'body', 'where it'),       # 二元函数
])
def test_变量和函数写法不拆(text, font, follow):
    p = paragraph(formula([char(c, i*5, i*5+5, font=font) for i, c in enumerate(text)]), *body(follow, len(text)*5))
    release_edge_brackets(p)
    assert [v.strip() for v in values(p)] == [text.strip()]


@pytest.mark.parametrize('mark', ['~', '¯'])
def test_补画的波浪号和上横线回到变量上(mark):
    p = paragraph(formula([char(mark, 101, 106, y=2)]), *body('is ', 80), formula([char('V', 101, 106, font='math')]), *body(' speed', 106))
    assert reattach_hats(p) == 1 and values(p) == [mark+'V']


@pytest.mark.parametrize('mark,y,font', [('~', 0, 'math'), ('~', 2, 'body'), ('¯', 0, 'math')])
def test_约等号和正文字母上的符号不移动(mark, y, font):
    p = paragraph(formula([char(mark, 101, 106, y=y)]), Part(pdf_character=char('n', 101, 106, font=font)), *body(' speed', 106))
    assert not reattach_hats(p)


def test_标号被切在字母与括号之间时一并还给正文():
    text = ' [001], b'
    p = paragraph(formula([char(c, i*5, i*5+5) for i, c in enumerate(text)]), *body(') Side part', len(text)*5))
    assert release_edge_brackets(p) == 1 and [v.strip() for v in values(p)] == ['[001]']


def test_函数名连同前面的变量与两侧公式并成一个式子():
    p = paragraph(formula([char('[', 0, 5, font='math')]), Part(pdf_character=char('a', 5, 10, font='var')), *body('sin', 11.5),
                  formula([char('(', 27, 32, font='math'), char('x', 32, 37, font='math'), char(')', 37, 42, font='math')]))
    assert join_function_calls(p) == 1 and values(p) == ['[asin(x)']
    assert not join_function_calls(p)


@pytest.mark.parametrize('word,lead', [('sin', None), ('gain', 'var'), ('sin', 'body')])
def test_普通单词和没有变量的函数名不并(word, lead):
    head = [Part(pdf_character=char('a', 25, 30, font=lead))] if lead else []
    p = paragraph(*body('as ', 5), *head, *body(word, 31), formula([char('(', 31+5*len(word), 36+5*len(word), font='math'), char('x', 60, 65, font='math')]))
    assert not join_function_calls(p)


def script(text, x, y, offset):
    part = formula([char(c, x+i*4, x+i*4+4, y=y, size=7) for i, c in enumerate(text)])
    part.pdf_formula.y_offset = offset
    return part


@pytest.mark.parametrize('y,wrong', [(-2.5, 0), (4, 0)])
def test_单独成段的角标按紧邻字符定高低(y, wrong):
    p = paragraph(*body('Co', 0), script('1/4', 10, y, wrong), *body('TaSe', 22))
    assert anchor_lone_scripts(p) == 1
    assert p.pdf_paragraph_composition[2].pdf_formula.y_offset == y
    assert not anchor_lone_scripts(p)


def test_偏移本就正确或离邻字很远的角标不动():
    good = paragraph(*body('Co', 0), script('2', 10, -2.5, -2.5), *body('is', 20))
    far = paragraph(*body('Co', 0), script('2', 40, -2.5, 0), *body('is', 80))
    assert not anchor_lone_scripts(good) and not anchor_lone_scripts(far)


def test_埃符号的圆圈回到A上且按A对齐基线():
    from linguafloat.document_scientific import normalize_formula_baseline
    p = paragraph(formula([char('6', 0, 5), char(' ', 5, 8), char('˚', 10, 13, y=-1.8)]), Part(pdf_character=char('A', 8, 15)), *body(', the', 15))
    assert reattach_hats(p) == 1 and [v.strip() for v in values(p)] == ['6', '˚A']
    f = formula([char('˚', 10, 13, y=-1.8), char('A', 8, 15)]).pdf_formula
    normalize_formula_baseline(f, 10)
    assert f.y_offset == pytest.approx(-1.8)


def test_温度单位的圆圈不挂到字母上():
    p = paragraph(formula([char('5', 0, 5), char('˚', 5, 8)]), Part(pdf_character=char('C', 8, 15)))
    assert not reattach_hats(p)
