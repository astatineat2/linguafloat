"""APS 快报类论文：无标题参考文献、角标归属、并排标签、字符映射与零宽字符。"""
from types import SimpleNamespace as NS

import pymupdf
import pytest
from babeldoc.format.pdf.document_il import (Box, GraphicState, PdfCharacter, PdfFormula, PdfLine, PdfParagraph, PdfStyle)
from babeldoc.format.pdf.document_il import PdfParagraphComposition as Part

import linguafloat.document_references as refs
from linguafloat.document_core import drop_invisible
from linguafloat.document_frontmatter import split_masthead_rows
from linguafloat.document_formula_boundaries import unfold_inline_wrap
from linguafloat.document_scientific import attach_script_bases
from linguafloat.document_structure import source_structure


def glyphs(text, x, y, font='body', size=10., order=1, step=5.):
    return [PdfCharacter(pdf_style=PdfStyle(graphic_state=GraphicState(), font_id=font, font_size=size),
                         box=Box(x+i*step, y, x+(i+1)*step, y+size), char_unicode=c, vertical=False, scale=1,
                         advance=step, render_order=order+i) for i, c in enumerate(text)]


def formula(chars):
    box = Box(min(c.box.x for c in chars), min(c.box.y for c in chars), max(c.box.x2 for c in chars), max(c.box.y2 for c in chars))
    return Part(pdf_formula=PdfFormula(box=box, pdf_character=chars, x_offset=0, y_offset=0, x_advance=0))


def para(*parts, size=10., debug_id='p'):
    items = []
    for p in parts:
        items += [p] if isinstance(p, Part) else [Part(pdf_character=c) for c in p]
    chars = [c for p in items for c in ([p.pdf_character] if p.pdf_character else p.pdf_formula.pdf_character)]
    box = Box(min(c.box.x for c in chars), min(c.box.y for c in chars), max(c.box.x2 for c in chars), max(c.box.y2 for c in chars))
    return PdfParagraph(box=box, pdf_style=PdfStyle(graphic_state=GraphicState(), font_id='body', font_size=size),
                        pdf_paragraph_composition=items, unicode=''.join(c.char_unicode for c in chars),
                        vertical=False, debug_id=debug_id, render_order=1)


def formulas(paragraph):
    return [''.join(c.char_unicode for c in p.pdf_formula.pdf_character)
            for p in paragraph.pdf_paragraph_composition if p.pdf_formula]


# ---- 角标归属 ----

def test_角标前的变量字母并入同一公式():
    p = para(glyphs('field ', 0, 100), glyphs('H', 30, 100, 'math'), formula(glyphs('pol', 35, 97, 'math', 7., step=3.)))
    assert attach_script_bases(p) == 1
    assert formulas(p) == ['Hpol']


@pytest.mark.parametrize('base,font', [('O', 'body'), ('spin', 'math')])
def test_化学式正文字母和完整单词不并入角标(base, font):
    p = para(glyphs('field ', 0, 100), glyphs(base, 30, 100, font),
             formula(glyphs('2', 30+5*len(base), 97, 'math', 7., step=3.)))
    assert attach_script_bases(p) == 0
    assert formulas(p) == ['2']


def test_离得远的变量字母不并入角标():
    p = para(glyphs('H', 30, 100, 'math'), formula(glyphs('2', 60, 97, 'math', 7., step=3.)))
    assert attach_script_bases(p) == 0


# ---- 首页并排标签 ----

def masthead(*parts, page_number=0, **kw):
    return NS(page_number=page_number, cropbox=NS(box=Box(0, 0, 600, 800)), pdf_paragraph=[para(*parts, size=7., **kw)])


def test_并排标签拆成两段且各按自己的绘制顺序():
    page = masthead(glyphs('Letter', 80, 730, 'bold', 7., 10), glyphs('Editors', 160, 730, 'bold', 7., 50))
    assert split_masthead_rows(page) == [dict(kind='masthead_rows', count=2)]
    assert [p.unicode for p in page.pdf_paragraph] == ['Letter', 'Editors']
    assert [p.render_order for p in page.pdf_paragraph] == [10, 50]
    assert len({p.debug_id for p in page.pdf_paragraph}) == 2


@pytest.mark.parametrize('x,y,number', [(118, 730, 0), (160, 300, 0), (160, 730, 3)])
def test_普通词距页面中部和非首页都不拆(x, y, number):
    page = masthead(glyphs('Letter', 80, y, 'bold', 7.), glyphs('Editors', x, y, 'bold', 7., 50), page_number=number)
    assert split_masthead_rows(page) == []
    assert len(page.pdf_paragraph) == 1


def test_居中且换字体的作者行与单位行拆开而普通两行标题不拆():
    page = masthead(glyphs('Takuya', 285, 740, 'roman', 7.), glyphs('DepartmentOfPhysics', 252.5, 730, 'italic', 7., 50))
    assert len(split_masthead_rows(page)) == 1
    same = masthead(glyphs('Takuya', 285, 740, 'roman', 7.), glyphs('DepartmentOfPhysics', 252.5, 730, 'roman', 7., 50))
    assert split_masthead_rows(same) == []


# ---- 零宽字符、页码、标识行 ----

def test_零宽字符被清除而正常文字和换行不变():
    assert drop_invisible('东\u200b\u200b方\ufeff大\u2060学') == '东方大学'
    assert drop_invisible('{"t":"东\\u200b方"}') == '{"t":"东方"}'
    assert drop_invisible('甲 乙\n{v1}\u00a0') == '甲 乙\n{v1}\u00a0'
    assert drop_invisible(None) is None


@pytest.mark.parametrize('text,expected', [('L041402-4', True), ('246601-4', True), ('Page 4 of 18', True), ('7', True),
                                           ('PRL-4', False), ('Table 4', False), ('see 12', False)])
def test_页码认刊号但不认正文(text, expected):
    assert bool(refs.FOLIO.fullmatch(text)) is expected


@pytest.mark.parametrize('text,kept', [('DOI: 10.1103/PhysRevLett.134.106801', True), ('doi:10.1000/abc', True),
                                       ('DOI: see the publisher page', False)])
def test_独立成行的DOI整行保留(text, kept):
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 200), text, fontsize=9)
        assert any(r['kind'] == 'identifier' for r in source_structure(page)['preserve']) is kept


# ---- 无标题参考文献 ----

@pytest.mark.parametrize('text,expected', [
    ('S. Nakatsuji, N. Kiyohara, and T. Higo, Nature (London) 527, 212 (2015).', True),
    ('E. Y. Tsymbal and I. Zutic, eds., Spintronics Handbook, 2nd ed. (CRC Press, Boca Raton, FL, 2019).', True),
    ('The sample was pressed at 300 K (see the methods section, 2019).', False)])
def test_括号地名与括号出版社算出版信息而普通括号年份不算(text, expected):
    assert bool(refs._bibliographic_publication(text)) is expected


def reference_rows(start, count, y0, text='A. Author and B. Writer, Phys. Rev. B 101, 220403 (2020).', x=60):
    return [dict(text=f'[{n}] {text}', box=(x, y0+i*20, x+230, y0+10+i*20), size=9, horizontal=True)
            for i, n in enumerate(range(start, start+count))]


def body_rows(end):
    return [dict(text='The magnetization of the sample increases with the applied stress', box=(60, y, 290, y+10),
                 size=10, horizontal=True) for y in range(80, end, 14)]


@pytest.fixture
def blank_page():
    with pymupdf.open() as doc:
        yield doc.new_page(width=612, height=792)


@pytest.mark.parametrize('case,accepted', [('接续', True), ('断号', False), ('下一页是正文列表', False), ('没有下一页', False)])
def test_页底少量文献须由下一页连续编号佐证(blank_page, case, accepted):
    rows = body_rows(560)+reference_rows(1, 3, 660)
    after = {'接续': reference_rows(4, 10, 80), '断号': reference_rows(9, 10, 80),
             '下一页是正文列表': reference_rows(4, 10, 80, 'Clean the sample and keep it dry.'), '没有下一页': []}[case]
    found = refs._untitled_numbered_candidate(rows, blank_page, lambda: (after, blank_page))
    assert bool(found and found.get('continued')) is accepted


def test_粗体卷号字框略高时仍按视觉行阅读():
    rows = [dict(text='527,', box=(200, 99, 215, 109), size=9), dict(text='Nature (London)', box=(80, 100, 190, 110), size=9),
            dict(text='212 (2015).', box=(80, 112, 130, 122), size=9)]
    assert [r['text'] for r in refs._reading_order(rows)] == ['Nature (London)', '527,', '212 (2015).']


# ---- 跨行等式、粗斜体、字符映射 ----

@pytest.mark.parametrize('lower_y,joined', [(20, True), (32, False)])
def test_等号前只有一个字母时跨行等式也能接回(lower_y, joined):
    chars = glyphs('σ', 193, 32, 'math')+glyphs('=167', 0, lower_y, 'math')
    for c in chars:
        c.visual_bbox = NS(box=c.box)
    unit = NS(formular=formula(chars).pdf_formula)
    result = unfold_inline_wrap(unit, NS(box=Box(0, 0, 200, 100), vertical=False, layout_label='plain text'), 10)
    assert (result is not unit) is joined
    if joined:
        assert {c.box.y for c in result.formular.pdf_character} == {32}
        assert [c.char_unicode for c in result.formular.pdf_character] == list('σ=167')


@pytest.mark.parametrize('name,bold,italic', [
    ('ABCDEF+AdvOT483a8203.B', True, False), ('AdvOT483a8203.I', False, True), ('AdvOT483a8203.BI', True, True),
    ('AdvOT483a8203', False, False), ('Times.B', False, False), ('AdvOT483a8203.Book', False, False)])
def test_只有APS字体名后缀补判粗斜体(name, bold, italic):
    from babeldoc.format.pdf.document_il.utils.fontmap import FontMapper
    from linguafloat.document_fonts import BabelDOCFontPolicy
    with BabelDOCFontPolicy('simsun', 'times'):
        face = FontMapper.map(FontMapper(NS()), NS(name=name, bold=False, italic=False), 'k')
    assert (face.is_bold, face.is_italic) == (bold, italic)


def test_APS数学字体按轮廓还原括号而未知轮廓不动(monkeypatch):
    import hashlib
    import io
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.recordingPen import RecordingPen
    from fontTools.pens.t2CharStringPen import T2CharStringPen
    import linguafloat.document_source_fidelity as fidelity

    def draw(pen, width):
        pen.moveTo((0, 0)); pen.lineTo((width, 0)); pen.lineTo((width, 500)); pen.closePath()
    glyph_set = {}
    for name, width in (('.notdef', 100), ('eth', 200), ('Thorn', 300)):
        pen = T2CharStringPen(500, None)
        draw(pen, width)
        glyph_set[name] = pen.getCharString()
    builder = FontBuilder(1000, isTTF=False)
    builder.setupGlyphOrder(list(glyph_set))
    builder.setupCharacterMap({0xf0: 'eth', 0xde: 'Thorn'})
    builder.setupCFF('AdvTest', {}, glyph_set, {})
    out = io.BytesIO()
    builder.font['CFF '].cff.compile(out, builder.font)
    known = RecordingPen()
    draw(known, 200)
    names = ('null', 'null')
    doc = NS(xref_get_key=lambda x, key: {'Encoding': ('xref', '7 0 R'), 'ToUnicode': names, 'FirstChar': ('int', '1'),
                                          'LastChar': ('int', '2'), 'Differences': ('array', '[1/eth/Thorn]')}[key],
             extract_font=lambda x: ('AdvTest', 'cff', 'Type1', out.getvalue()))
    assert fidelity._aps_cmap(doc, 5) is None  # 轮廓不在核对表里，一律不改
    font = __import__('fontTools.cffLib', fromlist=['CFFFontSet']).CFFFontSet()
    font.decompile(io.BytesIO(out.getvalue()), None)
    pen = RecordingPen()
    font[font.fontNames[0]].CharStrings['eth'].draw(pen)
    monkeypatch.setitem(fidelity._APS_MATH, hashlib.sha256(repr(pen.value).encode()).hexdigest(), ('eth', 0x28))
    data = fidelity._aps_cmap(doc, 5)
    assert b'<01> <0028>' in data and b'<02> <00de>' in data


# ---- 作者标识、裁剪文字、右括号、扫描省略号 ----

def front_doc(names, *, icon=True):
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)
    page.insert_text((200, 120), names, fontsize=10)
    page.insert_text((150, 134), 'Department of Physics, Tohoku University, Japan', fontsize=9)
    for y in range(300, 500, 14):
        page.insert_text((60, y), 'The magnetization of the sample increases with the applied stress field', fontsize=10)
    if icon:
        page.insert_link(dict(kind=pymupdf.LINK_URI, uri='https://orcid.org/0000-0002-4481-0801',
                              **{'from': pymupdf.Rect(270, 110, 280, 121)}))
    return doc


@pytest.mark.parametrize('names,icon,kept', [
    ('Takuya Aoyama * and Kenya Ohgushi', True, True), ('Takuya Aoyama * and Kenya Ohgushi', False, False),
    ('Register this author at the site to claim credit', True, False)])
def test_只有一个ORCID图标的作者行也整行保留(names, icon, kept):
    from linguafloat.document_frontmatter import plan_frontmatter
    with front_doc(names, icon=icon) as doc:
        plans = [p for p in plan_frontmatter(doc[0]) if p['kind'] == 'authors']
        assert bool(plans) is kept
        if kept:
            assert plans[0]['restore_links'] and plans[0]['box'][3] < 128


@pytest.mark.parametrize('printed', [False, True])
def test_原稿没有印出ORCID编号时不添加网址(printed):
    from linguafloat.document_publication import repair_author_identifiers
    with front_doc('Takuya Aoyama * and Kenya Ohgushi') as source, pymupdf.open() as target:
        if printed:
            source[0].insert_text((60, 200), 'orcid.org/0000-0002-4481-0801', fontsize=9)
        assert bool(repair_author_identifiers(source[0], target.new_page(width=600, height=800), ('simsun', 'times'))) is printed


@pytest.mark.parametrize('y,hidden', [(9.9, True), (9.0, False), (12, False)])
def test_几乎全在图框外的字不当正文而露出的字保留(y, hidden):
    from linguafloat.document_form_clip import exclusion
    box = Box(20, y-9.6 if hidden else y, 25, y+.2 if hidden else y+9)
    glyph = NS(box=box, visual_bbox=NS(box=box))
    assert bool(exclusion(glyph, Box(0, 10, 100, 100), ())) is hidden


def bracket_page(text, orphan_x, *, char=')'):
    p = para(glyphs(text, 50, 300))
    items = [c.pdf_character for c in p.pdf_paragraph_composition]
    from babeldoc.format.pdf.document_il import PdfSameStyleCharacters
    p.pdf_paragraph_composition = [Part(pdf_same_style_characters=PdfSameStyleCharacters(
        box=p.box, pdf_style=items[0].pdf_style, pdf_character=items))]
    p.layout_label = 'plain text'
    return NS(cropbox=NS(box=Box(0, 0, 600, 800)), pdf_paragraph=[p], pdf_character=glyphs(char, orphan_x, 300))


@pytest.mark.parametrize('text,shift,joined', [('Eqs.(3.10', 0, True), ('Eqs.(3.10)', 0, False), ('Eqs.(3.10', 40, False)])
def test_被公式编号区抢走的右括号放回正文(text, shift, joined):
    from linguafloat.document_geometry import restore_lost_brackets
    page = bracket_page(text, 50+5*len(text)+shift)
    assert bool(restore_lost_brackets(page)) is joined
    assert (page.pdf_paragraph[0].unicode.replace(' ', '') == text+')') is joined
    assert bool(page.pdf_character) is not joined


@pytest.mark.parametrize('source,target,ok', [
    ('Neutron scattering near the', '……附近的中子散射', False), ('Values 1, 2, ... are used', '采用 1、2……这些值', True),
    ('Neutron scattering', '中子散射', True)])
def test_扫描件译文不得凭空添加省略号(source, target, ok):
    from linguafloat.document_core import DocumentError
    from linguafloat.document_scan_validation import validate_scan_values
    if ok:
        validate_scan_values(source, target)
    else:
        with pytest.raises(DocumentError, match='省略号'):
            validate_scan_values(source, target)


@pytest.mark.parametrize('height,obstacle,limit', [
    (100, (315, 0, 560, 400), 307), (100, (299, 0, 560, 400), 297.5), (100, (315, 500, 560, 700), None), (20, (315, 0, 560, 400), None)])
def test_多行正文扩框不紧贴右栏(height, obstacle, limit):
    from linguafloat.document_layout import gutter_limit
    assert gutter_limit(Box(52, 200, 297, 200+height), [obstacle], 10) == limit


# ---- 居中标题与机构链接 ----

@pytest.mark.parametrize('rows,wanted', [
    ([(200, 700, 412, 715)], True),                              # 单行题目
    ([(150, 700, 462, 715), (250, 684, 362, 699)], True),        # 两行题目，各自居中
    ([(54, 700, 558, 715)], True),                               # 几乎占满整行的机构名
    ([(50, 700, 300, 715)], False),                              # 靠左的标题
    ([(50, 700, 562, 715), (50, 684, 562, 699)], False),         # 整栏宽的正文也关于中线对称
])
def test_只有单独居中的题目译文才居中(rows, wanted):
    from linguafloat.document_layout import centered_in_source
    box = Box(min(r[0] for r in rows), min(r[1] for r in rows), max(r[2] for r in rows), max(r[3] for r in rows))
    body = [(50, 500, 562, 512), (50, 486, 562, 498), (50, 472, 562, 484), (10, 200, 20, 600)]
    assert centered_in_source(box, rows+body, (0, 0, 612, 792), 14) is wanted


def test_各行移到原框正中而超宽时不动():
    from linguafloat.document_layout import center_lines
    unit = lambda x, x2, y: NS(box=Box(x, y, x2, y+10), unicode='字', is_space=False, x=x, y=y, _lf_line_y=y)
    placed = center_lines([unit(100, 110, 50), unit(110, 120, 50), unit(100, 110, 30)], Box(100, 30, 200, 60))
    assert [(u.x, u.y) for u in placed] == [(140, 50), (150, 50), (145, 30)]
    wide = [unit(100, 350, 50)]
    assert center_lines(wide, Box(100, 30, 200, 60)) is wide


def test_机构行译文后仍可点到原来的机构链接():
    from linguafloat.document_frontmatter import restore_affiliation_links
    plan = dict(lines=[dict(box=[50, 100, 400, 112]), dict(box=[50, 114, 400, 126])])
    with pymupdf.open() as doc:
        doc.new_page()
        doc.new_page()
        source, page = doc[0], doc[1]
        for y, uri in ((102, 'https://ror.org/a'), (116, 'https://ror.org/b'), (300, 'https://example.org/x')):
            source.insert_link({'kind': pymupdf.LINK_URI, 'from': pymupdf.Rect(80, y, 200, y+9), 'uri': uri})
        data = doc.tobytes()
    with pymupdf.open('pdf', data) as doc:
        source, page = doc[0], doc[1]
        places = [(0, [120, 100, 300, 112]), (1, [140, 114, 280, 126])]
        restore_affiliation_links(source, page, plan, places)
        data = doc.tobytes()
    with pymupdf.open('pdf', data) as doc:
        restore_affiliation_links(doc[0], doc[1], plan, places)  # 已有的链接不重复添加
        data = doc.tobytes()
    with pymupdf.open('pdf', data) as doc:
        assert [(l['uri'], round(l['from'].x0)) for l in doc[1].get_links()] == [('https://ror.org/a', 120), ('https://ror.org/b', 140)]
