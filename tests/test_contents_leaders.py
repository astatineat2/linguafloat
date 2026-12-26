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
