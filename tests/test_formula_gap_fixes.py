"""电子版 PDF 缺字、首页丢内容、重复请求三类问题的回归测试。"""
import copy
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pymupdf
import pytest
from babeldoc.format.pdf.document_il import Box, GraphicState, Page, PdfCharacter, PdfLine, PdfParagraph, PdfStyle
from babeldoc.format.pdf.document_il import PdfParagraphComposition as Part
from babeldoc.format.pdf.document_il.midend.il_translator import FormulaPlaceholder

from linguafloat.document_core import DocumentError, JobControl, JobStore
from linguafloat.document_frontmatter import plan_frontmatter, repair_frontmatter
from linguafloat.document_richtext import _effective_state, restore_source_styles
from linguafloat.document_scientific import (_slot_sentences, added_ellipsis, check_formula_tokens,
                                             order_approved, translate_formula_segments)


def formula_input(text, *glyphs):
    return NS(unicode=text, placeholders=[FormulaPlaceholder(
        i, NS(pdf_character=[NS(char_unicode=g)], y_offset=0), f'{{v{i}}}', '') for i, g in enumerate(glyphs, 1)])


@pytest.fixture
def translator(tmp_path):
    store = JobStore(tmp_path/'cache.sqlite3')
    t = NS(store=store, retries=0, control=JobControl(), job=NS(relayout_only=False, target='zh-Hans'), location='第 3 页',
           cache_key=lambda m: json.dumps(m, ensure_ascii=False),
           messages=lambda text: [dict(content='翻译'), dict(content=text)])
    yield t
    store.close()


def reply(translator, *answers):
    """依次返回答案并像真实接口一样写入缓存；记录每次请求。"""
    calls, queue = [], list(answers)

    def request(messages, **kwargs):
        key = translator.cache_key(messages)
        if (cached := translator.store.get(key)) is not None:
            return cached
        assert not translator.job.relayout_only
        calls.append(copy.deepcopy(messages))
        value = queue.pop(0)
        value = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        translator.store.put(key, value)
        return value
    translator.request = request
    return calls


SCA = 'The SCA {v1} is independent of {v2}.'


def test_整句翻译保留谓语且只请求一次(translator):
    calls = reply(translator, [dict(id=0, output='SCA <k1/>与<k2/>无关。')])
    assert translate_formula_segments(formula_input(SCA, 'σ', 'Γ'), translator) == 'SCA {v1}与{v2}无关。'
    assert len(calls) == 1
    assert json.loads(calls[0][1]['content'])['sentences'][0]['input'] == 'The SCA <k1>σ</k1> is independent of <k2>Γ</k2>.'


@pytest.mark.parametrize('bad', ['SCA <k1/>与……<k2/>。', 'SCA <k1/>与<k2/>。', 'SCA 与<k2/>无关。',
                                 'SCA <k1/>与<k2/><k2/>无关。', 'SCA <k1/>与<k2/>和<k9/>无关。', ['SCA', '无关']])
def test_省略号缺谓语或公式不对都要纠错(translator, bad):
    calls = reply(translator, [dict(id=0, output=bad)], [dict(id=0, output='SCA <k1/>与<k2/>无关。')])
    ti = formula_input(SCA, 'σ', 'Γ')
    assert translate_formula_segments(ti, translator) == 'SCA {v1}与{v2}无关。'
    assert len(calls) == 2 and json.loads(calls[1][1]['content'])['sentences'][0]['check']
    # 合格结果进缓存，坏译文不再出现；仅重新排版得到同样结果。
    translator.job.relayout_only = True
    assert translate_formula_segments(ti, translator) == 'SCA {v1}与{v2}无关。'
    assert len(calls) == 2


DIVERGE = 'This contribution is diverging as {v1} when {v2}.'


def test_公式随中文换位且离线重排结果相同(translator):
    calls = reply(translator, [dict(id=0, output='当<k2/>时，这一贡献按<k1>1/Γ</k1>发散。')])
    ti = formula_input(DIVERGE, '1/Γ', 'Γ→0')
    good = '当{v2}时，这一贡献按{v1}发散。'
    assert translate_formula_segments(ti, translator) == good
    assert order_approved(ti, good, translator.store)
    translator.job.relayout_only = True
    assert translate_formula_segments(ti, translator) == good and len(calls) == 1


def test_换位许可只对核准的段落公式和顺序有效(translator):
    reply(translator, [dict(id=0, output='当<k2/>时，这一贡献按<k1/>发散。')])
    ti = formula_input(DIVERGE, '1/Γ', 'Γ→0')
    good = translate_formula_segments(ti, translator)
    # 没有许可时仍要求与原文同序；公式多一个或少一个，有许可也不放行。
    assert not check_formula_tokens(ti, good)
    assert check_formula_tokens(ti, good, reordered=True)
    assert not check_formula_tokens(ti, '当{v2}时，按{v2}发散。', reordered=True)
    assert not order_approved(ti, '按{v1}发散，当{v2}时。', translator.store)
    assert not order_approved(formula_input(DIVERGE, '1/T', 'T→0'), good, translator.store)
    assert not order_approved(ti, good, None)


def test_紧贴公式的元素符号和括号内缩写不得丢失(translator):
    ti = formula_input('It is allowed in the Mn{v1}compounds.', '3X')
    assert check_formula_tokens(ti, '在 Mn{v1} 化合物中允许。')
    assert not check_formula_tokens(ti, '在 {v1} 化合物中允许。')
    assert not check_formula_tokens(ti, '在 {v1} 化合物 Mn 中允许。')
    calls = reply(translator, [dict(id=0, output='在 <k1/> 化合物中允许。')], [dict(id=0, output='在 Mn<k1/> 化合物中允许。')])
    assert translate_formula_segments(ti, translator) == '在 Mn{v1} 化合物中允许。'
    assert 'Mn' in json.loads(calls[1][1]['content'])['sentences'][0]['check']
    spot = formula_input('Focused with {v1}FWHM) diameter.', 'a 3 μm (')
    assert check_formula_tokens(spot, '聚焦直径为 {v1}FWHM）。')
    assert not check_formula_tokens(spot, '聚焦直径为 {v1}。')


def test_公式前的普通单词和缩写不当成元素符号():
    for word in ('In', 'As', 'SOC', 'AFMs', 'the'):
        ti = formula_input(word+'{v1}we see a change.', 'x')
        assert check_formula_tokens(ti, '我们在 {v1} 中看到变化。')
    # 有空格隔开的元素符号不属于同一个记号。
    assert check_formula_tokens(formula_input('For Fe {v1} is small.', 'x'), '{v1} 对 Fe 较小。')


def test_要求保留的复数缩写写进请求且只在需要时出现(translator):
    calls = reply(translator, [dict(id=0, output='AFM 中的 <k1/> 较大。')])
    assert translate_formula_segments(formula_input('The {v1} is large in AFMs.', 'σ'), translator) == 'AFM 中的 {v1} 较大。'
    assert json.loads(calls[0][1]['content'])['sentences'][0]['keep'] == ['AFM']
    calls = reply(translator, [dict(id=0, output='SCA <k1/>与<k2/>无关。')])
    translate_formula_segments(formula_input(SCA, 'σ', 'Γ'), translator)
    assert 'keep' not in json.loads(calls[0][1]['content'])['sentences'][0]


def test_只有不合格的那一句退回碎片译法(translator):
    ti = formula_input('First {v1} was measured. Then {v2} increased.', 'A', 'B')
    calls = reply(translator,
                  [dict(id=0, output='首先测量了<k1/>。'), dict(id=1, output='随后……<k2/>。')],
                  [dict(id=1, output='随后……<k2/>。')],
                  [dict(id=0, output='随后'), dict(id=2, output='增大。')])
    assert translate_formula_segments(ti, translator) == '首先测量了{v1}。随后{v2}增大。'
    assert [f['input'] for f in json.loads(calls[2][1]['content'])['fragments']] == ['Then ', ' increased.']


def test_失败后再次运行不重付已合格的句子(translator):
    ti = formula_input('First {v1} was measured. Then {v2} increased.', 'A', 'B')
    good, bad = dict(id=0, output='首先测量了<k1/>。'), dict(id=1, output='随后……<k2/>。')
    pieces = [dict(id=0, output='随后……'), dict(id=2, output='增大。')]
    reply(translator, [good, bad], [bad], pieces, *['随后……']*4)
    with pytest.raises(DocumentError, match='省略号'):
        translate_formula_segments(ti, translator)
    calls = reply(translator, [dict(id=1, output='随后<k2/>增大。')])
    assert translate_formula_segments(ti, translator) == '首先测量了{v1}。随后{v2}增大。'
    assert len(calls) == 1


def test_整句译法不得改动跨公式的小数(translator):
    ti = formula_input('The pressure was 54.{v1} during the run.', '5 kPa')
    calls = reply(translator, [dict(id=0, output='实验期间压力为 54。<k1/>，保持不变。')],
                  [dict(id=0, output='实验期间压力为 54.<k1/>。')])
    assert translate_formula_segments(ti, translator) == '实验期间压力为 54.{v1}。'
    assert len(calls) == 2


def test_同一片段失败后提示词逐次不同且有限次停止(translator):
    calls = reply(translator, [dict(id=0, output='由于……')], *['由于……']*4)
    with pytest.raises(DocumentError, match='已停止重试'):
        translate_formula_segments(formula_input('Since {v1}', 'A'), translator, whole_sentences=False)
    keys = [json.dumps(c, ensure_ascii=False) for c in calls]
    assert len(calls) == 5 and len(set(keys)) == 5


def test_原文本来就有省略号时允许保留():
    assert added_ellipsis('from A to B', '从 A 到……')
    assert added_ellipsis('from A to B', '从 A 到...')
    assert not added_ellipsis('n = 1, 2, ..., N', 'n = 1、2、……、N')
    assert not added_ellipsis('Error is 5.0%. Then stop.', '误差为 5.0%。随后停止。')


def test_切句不切断缩写和格式标签():
    assert _slot_sentences('See Fig. {v1} and Eq. {v2}. The end.') == ['See Fig. {v1} and Eq. {v2}.', 'The end.']
    assert _slot_sentences('By H. Zhao et al. The SCA grows.') == ['By H. Zhao et al. The SCA grows.']
    tagged = "<style id='1'>One. Two</style> three."
    assert _slot_sentences(tagged) == [tagged]


def test_重复设置的图形状态视为相同():
    assert _effective_state('/A gs 0 g /B gs /A gs 0 g /B gs') == _effective_state('/A gs /B gs 0 g')
    assert _effective_state('0 0 1 rg 0 g') == _effective_state('0 g')
    assert _effective_state('0 0 1 rg') != _effective_state('0 g')
    assert _effective_state('/P cs 1 scn') != _effective_state('/Q cs 1 scn')
    assert _effective_state('0 G 0 0 1 rg') != _effective_state('0 0 1 rg')
    assert _effective_state('/A gs /B gs') != _effective_state('/B gs /A gs')
    clip = 'q 0 0 5 5 re W n 0 g 0 g'
    assert _effective_state(clip) == clip


def paragraph(*runs):
    chars, x = [], 0
    for text, font, state in runs:
        for c in text:
            chars.append(PdfCharacter(box=Box(x, 0, x+5, 9), char_unicode=c, xobj_id=0, pdf_character_id=x,
                pdf_style=PdfStyle(font_id=font, font_size=6 if font == 'gap' else 9,
                                   graphic_state=GraphicState(passthrough_per_char_instruction=state))))
            x += 5
    return PdfParagraph(pdf_style=chars[0].pdf_style, unicode=''.join(r[0] for r in runs),
                        pdf_paragraph_composition=[Part(pdf_line=PdfLine(pdf_character=chars))])


def test_另一种字体的词间空格不把正文切成逐词片段():
    p = paragraph(('one', 'body', '0 g'), (' ', 'gap', '0 0 1 rg'), ('two', 'body', '0 g 0 g'), (' ', 'gap', '0 g'), ('three', 'body', '0 g'))
    restore_source_styles(Page(pdf_paragraph=[p]))
    assert len(p.pdf_paragraph_composition) == 1
    assert ''.join(c.char_unicode for c in p.pdf_paragraph_composition[0].pdf_same_style_characters.pdf_character) == 'one two three'


@pytest.mark.parametrize('font,state', [('italic', '0 g'), ('body', '1 0 0 rg')])
def test_真正的斜体和颜色仍单独成段(font, state):
    p = paragraph(('one', 'body', '0 g'), (' ', 'gap', '0 g'), ('two', font, state), (' ', 'gap', '0 g'), ('three', 'body', '0 g'))
    restore_source_styles(Page(pdf_paragraph=[p]))
    texts = [''.join(c.char_unicode for c in q.pdf_same_style_characters.pdf_character).strip() for q in p.pdf_paragraph_composition]
    assert [t for t in texts if t] == ['one', 'two', 'three']


def front_page(*rows):
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    def centered(y, text, size=9):
        page.insert_text((306-pymupdf.get_text_length(text, 'helv', size)/2, y), text, fontsize=size)
    for y, text in rows:
        centered(y, text)
    for i in range(12):
        centered(300+i*12, 'Body text long enough to define the column width of this paper, with words filling it. More words.')
    return doc


ROWS = [(100, '1Laboratory for Photonics, University of Iowa, Iowa City, Iowa 52242, USA'),
        (111, '2Department of Physics and Institute for Optical Sciences, University of Toronto,'),
        (122, '60 Saint George Street, Toronto, Ontario M5S 1A7, Canada'),
        (133, '(Received 2 February 2006; published 19 June 2006)')]


def affiliations(rows):
    with front_page(*rows) as doc:
        return next(p for p in plan_frontmatter(doc[0]) if p['kind'] == 'affiliations')


def test_居中单位的门牌号续行并入且不吞收稿日期():
    plan = affiliations(ROWS)
    assert len(plan['lines']) == 2
    assert plan['lines'][1]['text'].endswith('Toronto, 60 Saint George Street, Toronto, Ontario M5S 1A7, Canada')
    assert 'Received' not in ''.join(l['text'] for l in plan['lines'])
    assert plan['box'][3] < 133


def test_没有续行的单位分组保持不变():
    plan = affiliations([ROWS[0], (111, '2Department of Physics, University of Toronto, Canada'), ROWS[3]])
    assert [l['text'][0] for l in plan['lines']] == ['1', '2']
    assert plan['lines'][1]['text'].endswith('Canada')


def test_首页信息处理完还原请求位置():
    with front_page(*ROWS) as doc, front_page(*ROWS) as out:
        t = NS(location='文档', control=JobControl(), job=NS(skip_references=False, target='zh-Hans'),
               translate_fragment=lambda text, *a, **k: '单位译文')
        repair_frontmatter(doc[0], out[0], t)
        assert t.location == '文档'


def audit():
    path = Path(__file__).parents[1]/'scripts'/'pdf_blind_audit.py'
    if str(path.parent) not in sys.path:
        sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location('pdf_blind_audit_gap', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_盲审能查出译文新增的省略号():
    check = audit().added_ellipsis
    assert '译文 1 处' in check('The value is large.', '该值……较大。')
    assert not check('Contents .......... 3', '目录 .......... 3')
    assert not check('n = 1, 2, …, N', 'n = 1，2，……，N')
