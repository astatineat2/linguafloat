"""带引导点的目录、缩略语表按行拆开；所有格撇号与英文目录条目漏译。"""
from types import SimpleNamespace as NS

import pytest
from babeldoc.format.pdf.document_il import Box, PdfSameStyleCharacters
from babeldoc.format.pdf.document_il import PdfParagraphComposition as Part

from linguafloat.document_leaders import (glossary_entries, leader_entries, refill_leaders, split_leader_rows, take_leaders)
from linguafloat.document_richtext import _join_word_spaces
from linguafloat.document_scientific import missing_body_translation
from test_aps_letter_layout import glyphs, para

PAGE = Box(0, 0, 300, 400)


def line(y, *pieces):
    """pieces 为 (x, 文字)；返回 (词, 字)。"""
    words, chars = [], []
    for x, text in pieces:
        for word in text.split():
            start = x + text.index(word) * 5
            words.append((word, (start, y, start + 5 * len(word), y + 10)))
        chars += glyphs(text, x, y)
    return words, chars


def dots(y, start, number, edge=290):
    x = edge - 5 * len(number)
    pieces = [(p, '.') for p in range(start, x - 5, 10)]
    return line(y, *pieces, (x, number))


def contents(rows):
    words, chars = [], []
    for w, c in rows:
        words += w
        chars += c
    return words, chars


def toc_rows():
    rows = []
    for i, (mark, title, number) in enumerate([('1.1', 'Unit cell', '2'), ('1.2', 'Host lattice', '6'), ('', 'Exchange', '8'), ('2.1', 'Growth', '12')]):
        y = 300 - 15 * i
        head = line(y, *([(20, mark)] if mark else []), (50, title))
        tail = dots(y, 60 + 5 * len(title), number)
        rows.append((head[0] + tail[0], head[1] + tail[1]))
    return rows


def page_of(chars, words=None):
    return NS(page_number=0, pdf_paragraph=[para(chars, debug_id='m')], pdf_character=[], cropbox=NS(box=PAGE))


def text(paragraph):
    from linguafloat.document_scientific import composition_chars
    return ''.join(c.char_unicode for p in paragraph.pdf_paragraph_composition for c in composition_chars(p))


def test_带引导点的目录按条目拆开且编号页码留在原位():
    words, chars = contents(toc_rows())
    page = page_of(chars)
    before = sorted(''.join(c.char_unicode for c in chars).replace(' ', ''))
    assert split_leader_rows(page, words) == [dict(kind='native_leader_entries', count=4)]
    assert [text(p) for p in page.pdf_paragraph] == ['Unit cell', 'Host lattice', 'Exchange', 'Growth']
    after = ''.join(map(text, page.pdf_paragraph)) + ''.join(c.char_unicode for c in page.pdf_character)
    assert sorted(after.replace(' ', '')) == before
    assert all(p.box.x == 50 for p in page.pdf_paragraph)


def test_折行标题与页码合成一个条目():
    rows = toc_rows()
    first = line(240, (20, '2.2'), (50, 'Neutron powder diffraction of cobalt samples'))
    second, tail = line(225, (50, 'at low temperature')), dots(225, 150, '14')
    rows += [first, (second[0] + tail[0], second[1] + tail[1])]
    words, _ = contents(rows)
    assert [len(e[0]) for e in leader_entries(words, PAGE)] == [1, 1, 1, 1, 2]


def test_短的章标题不会吞掉上一行():
    rows = toc_rows()
    words, _ = contents(rows + [line(240, (20, 'Preface')), line(225, (20, 'References'), (285, '9'))])
    assert [len(e[0]) for e in leader_entries(words, PAGE)] == [1, 1, 1, 1, 1]


@pytest.mark.parametrize('rows', [
    [line(300 - 15 * i, (20, f'Sample {i} was heated to'), (270, str(100 + i))) for i in range(6)],
    [line(300 - 15 * i, (20, 'and so on ... 12')) for i in range(6)],
])
def test_行尾有数字的正文和省略号不当目录(rows):
    words, chars = contents(rows)
    page = page_of(chars)
    assert not split_leader_rows(page, words)
    assert len(page.pdf_paragraph) == 1 and not page.pdf_character


def test_缩略语表按行拆开且缩写不送翻译():
    rows = [line(300 - 15 * i, (20, a), (70, b)) for i, (a, b) in enumerate([
        ('2D', 'two dimensional'), ('AFM', 'antiferromagnetic'), ('CDW', 'charge density wave'), ('MPMS', 'magnetic property system')])]
    words, chars = contents(rows)
    page = page_of(chars)
    split_leader_rows(page, words)
    assert [text(p) for p in page.pdf_paragraph] == ['two dimensional', 'antiferromagnetic', 'charge density wave', 'magnetic property system']
    assert ''.join(c.char_unicode for c in page.pdf_character) == '2DAFMCDWMPMS'


def test_大写开头的普通段落不当缩略语表():
    rows = [line(300 - 15 * i, (20, t)) for i, t in enumerate(['The sample was cooled', 'Neutron data were', 'After this we find', 'Results are shown'])]
    words, _ = contents(rows)
    assert not glossary_entries(words, PAGE)


def test_引导点补到译文末尾且不越过页码():
    words, chars = contents(toc_rows())
    page = page_of(chars)
    split_leader_rows(page, words)
    frames = {id(p): p.box for p in page.pdf_paragraph}
    leaders = take_leaders(page)
    assert leaders and all(c.char_unicode == '.' for c in leaders)
    assert '1.11.2' in ''.join(c.char_unicode for c in page.pdf_character if c.box.x < 40)
    page.pdf_paragraph[0].pdf_paragraph_composition = para(glyphs('晶胞', 50, 300, step=10.)).pdf_paragraph_composition
    assert refill_leaders(page, leaders, lambda p: frames[id(p)]) > 0
    row = sorted(c.box.x for c in page.pdf_character if c.char_unicode == '.' and abs(c.box.y - 300) < 1 and c.box.x > 45)
    assert 70 < row[0] < 90 and row[-1] + 5 < 285
    assert {round(b - a) for a, b in zip(row, row[1:])} == {10}


def run(chars, font):
    p = para(chars)
    style = chars[0].pdf_style
    return Part(pdf_same_style_characters=PdfSameStyleCharacters(box=p.box, pdf_style=style, pdf_character=chars))


def test_换了字体的所有格撇号并回单词():
    parts = [run(glyphs('Hirsch', 0, 100), 'body'), run(glyphs('’', 30, 100, 'quote'), 'quote'), run(glyphs('s device', 35, 100), 'body')]
    assert len(_join_word_spaces(parts)) == 1


@pytest.mark.parametrize('mark,x,after', [('’', 30, 40), ('*', 30, 35), ('’', 34, 39)])
def test_离开字母的引号和其他符号仍单独保留样式(mark, x, after):
    parts = [run(glyphs('Hirsch', 0, 100), 'body'), run(glyphs(mark, x, 100, 'quote'), 'quote'), run(glyphs('s device', after, 100), 'body')]
    assert len(_join_word_spaces(parts)) == 3


@pytest.mark.parametrize('source', ['2. skew-scattering mechanism 1223', '2. Skew-scattering mechanism 1223'])
def test_整条英文目录原样返回算漏译(source):
    assert missing_body_translation(source, source, 'zh-Hans')
    assert not missing_body_translation(source, '2. 斜散射机制 1223', 'zh-Hans')


@pytest.mark.parametrize('source', ['A. Smith and Co', '1. NbSe2 12', '3. in situ', 'J. Phys. 12', '2. Gicela Saucedo 14', '3. Arabidopsis thaliana 21'])
def test_人名缩写材料名原样返回不算漏译(source):
    assert not missing_body_translation(source, source, 'zh-Hans')


@pytest.mark.parametrize('word,target,wanted', [
    ('and', 'zh-Hans', '以及'), ('and', 'ja', None), ('band', 'zh-Hans', None), ('or not', 'zh-Hans', None)])
def test_公式之间单独的连接词换成固定译法(word, target, wanted):
    from linguafloat.document_scientific import translate_lone_connectives
    p = para(glyphs(word, 0, 100))
    assert translate_lone_connectives(NS(pdf_paragraph=[p]), target) == bool(wanted)
    assert p.unicode == (wanted or word)


@pytest.mark.parametrize('neighbour,widened', [(None, True), (16, False), (60, True)])
def test_连接词框放宽到两个汉字且不压右边内容(neighbour, widened):
    from linguafloat.document_scientific import translate_lone_connectives
    p = para(glyphs('or', 0, 100))
    p.box.x2 = p.box.x + 9
    p.pdf_style.font_size = 10
    others = [] if neighbour is None else [NS(box=Box(neighbour, p.box.y, neighbour + 40, p.box.y2), vertical=False, pdf_paragraph_composition=[])]
    before = p.box.x2
    p.unicode = 'and'
    p.pdf_paragraph_composition = para(glyphs('and', 0, 100)).pdf_paragraph_composition
    assert translate_lone_connectives(NS(pdf_paragraph=[p, *others]), 'zh-Hans') == 1
    assert (p.box.x2 >= p.box.x + 20) == widened
    assert widened or p.box.x2 == before


def contents_page(frames, numbers_inside):
    """译文已写好的三条目录；页码在标题段内，或另成一段。"""
    paragraphs, words, boxes = [], [], {}
    for i, (rows, number) in enumerate(frames):
        top = 300 - 40 * i
        low = top - 12 * (rows - 1)
        words.append((number, (290 - 5 * len(number), low, 290, low + 10)))
        chars = glyphs('A.Title', 20, top) + (glyphs(number, 60, top) if numbers_inside else [])
        p = para(chars, debug_id=f'm-toc{i}')
        boxes[id(p)] = Box(20, low, 290 if numbers_inside else 200, top + 10)
        paragraphs.append(p)
        if not numbers_inside:
            paragraphs.append(para(glyphs(number, 290 - 5 * len(number), low), debug_id=f'n{i}'))
    return NS(pdf_paragraph=paragraphs, pdf_character=[]), words, lambda p: boxes.get(id(p))


def number_places(page):
    from linguafloat.document_scientific import composition_chars
    chars = [c for p in page.pdf_paragraph for part in p.pdf_paragraph_composition for c in composition_chars(part)]
    return [(c.char_unicode, c.box.x2, c.box.y) for c in chars if c.char_unicode.isdigit()]


@pytest.mark.parametrize('inside', [True, False])
def test_无引导点目录的页码回到页码栏并与译文末行对齐(inside):
    from linguafloat.document_leaders import align_contents_numbers
    page, words, box = contents_page([(1, '3'), (2, '5'), (1, '8')], inside)
    assert align_contents_numbers(page, words, box) == (3 if inside else 1)
    assert number_places(page) == [('3', 290, 300), ('5', 290, 260), ('8', 290, 220)]


def test_页码不成栏或不是目录时不移动():
    from linguafloat.document_leaders import align_contents_numbers
    page, words, box = contents_page([(1, '3'), (2, '5')], True)
    before = number_places(page)
    assert align_contents_numbers(page, words, box) == 0 and number_places(page) == before
    page, words, box = contents_page([(1, '3'), (2, '5'), (1, '8')], True)
    for p in page.pdf_paragraph:
        p.debug_id = 'body'
    before = number_places(page)
    assert align_contents_numbers(page, words, box) == 0 and number_places(page) == before


LONG = 'The use of ohmic contacts instead of tunnel barriers gives '


def joined_para(chars, debug_id):
    """与解析结果一致：整段是一串同样式字符。"""
    p = para(chars, debug_id=debug_id)
    p.pdf_paragraph_composition = [run(chars, 'body')]
    return p


def broken_page(tail, head, x=0, y=88, extra='', layout='plain text'):
    left, right = joined_para(glyphs(LONG + tail, 0, 100), 'l'), joined_para(glyphs(head, x, y), 'r')
    left.layout_label, right.layout_label = 'plain text', layout
    paragraphs = [left, right]
    if extra:
        paragraphs.append(joined_para(glyphs(extra, 0, 20), 'e'))
        paragraphs[-1].layout_label = 'plain text'
    return NS(pdf_paragraph=paragraphs, pdf_character=[])


def test_同栏误拆在词中的段落整段并回():
    from linguafloat.document_geometry import join_hyphenated_paragraphs
    page = broken_page('inho-', 'mogeneous current injection')
    assert join_hyphenated_paragraphs(page)[0]['merged']
    assert len(page.pdf_paragraph) == 1 and 'inho-mogeneous current' in page.pdf_paragraph[0].unicode


def test_换栏断开的词接回左栏且右栏段落保留():
    from linguafloat.document_geometry import join_hyphenated_paragraphs
    page = broken_page('(Wun-', 'derlich et al., 2009).', x=600, y=300, extra='see Wunderlich for details')
    assert not join_hyphenated_paragraphs(page)[0]['merged']
    assert text(page.pdf_paragraph[0]).endswith('(Wunderlich')
    assert text(page.pdf_paragraph[1]) == 'et al., 2009).'


@pytest.mark.parametrize('tail,head,x,y', [
    ('(Wun-', 'derlich et al.', 600, 300),
    ('inho-', 'Mogeneous current', 0, 88),
    ('the end.', 'mogeneous current', 0, 88),
    ('inho-', 'mogeneous current', 0, 40)])
def test_没有把握的断词和正常段落不并(tail, head, x, y):
    from linguafloat.document_geometry import join_hyphenated_paragraphs
    page = broken_page(tail, head, x, y)
    assert join_hyphenated_paragraphs(page) == []
    assert [text(p) for p in page.pdf_paragraph] == [LONG + tail, head]


@pytest.mark.parametrize('x,font,joined', [(50, 'body', True), (56, 'body', False), (50, 'other', False)])
def test_版面框切在词中时行首残段并回(x, font, joined):
    from linguafloat.document_geometry import join_clipped_line_heads
    head, body = joined_para(glyphs('ICN2-Inst', 5, 100), 'h'), joined_para(glyphs('itut Catala', x, 100, font), 'b')
    head.layout_label, body.layout_label = 'fallback_line', 'plain text'
    page = NS(pdf_paragraph=[head, body], pdf_character=[])
    assert bool(join_clipped_line_heads(page)) == joined
    assert [text(p) for p in page.pdf_paragraph] == (['ICN2-Institut Catala'] if joined else ['ICN2-Inst', 'itut Catala'])


@pytest.mark.parametrize('source,wanted', [('Cr´epieux-Bruno', 'Crépieux-Bruno'), ('f¨ur', 'für'), ('5 ´ 3', '5 ´ 3'), ('a´b', 'a´b')])
def test_目录文字里的重音符号合成(source, wanted):
    from linguafloat.document_geometry import compose_spacing_diacritics
    assert compose_spacing_diacritics(source) == wanted
