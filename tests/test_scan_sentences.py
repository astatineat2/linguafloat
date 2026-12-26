"""跨栏、跨页断句的衔接。"""
from linguafloat.document_scan_ir import InlineMathCrop, ScanBlock, ScanPageIR
from linguafloat.document_scan_sentences import join_across_pages, join_within_page


def _block(page, order, text, *, col=0, kind="paragraph", maths=()):
    crops = [InlineMathCrop(m, (0, 0, 5, 5), 5, 5, 0, b"png"+m.encode(), "x") for m in maths]
    return ScanBlock(f"P{page+1}-B{order+1:02d}", page, col, order, kind, (0, 0, 10, 10), text, inline_maths=crops)


def _page(number, *blocks):
    return ScanPageIR(number, 100, 100, [(0, 0, 50, 100)], list(blocks))


LONG = "The Néel transition was first observed by neutron diffraction. "


def _texts(ir):
    return [b.source_text for b in ir.blocks]


def test_换栏的半句并回前段():
    ir = join_within_page(_page(0, _block(0, 0, LONG+"This effect is of"),
                                _block(0, 1, "great importance (see Fig. 3). Later work agrees.", col=1)))
    assert _texts(ir) == [LONG+"This effect is of great importance (see Fig. 3).", "Later work agrees."]


def test_图表不打断衔接且式子随文字搬动():
    ir = join_within_page(_page(0, _block(0, 0, LONG+"The value of", maths=()),
                                _block(0, 1, "", kind="figure"), _block(0, 2, "FIG. 1. Text", kind="caption"),
                                _block(0, 3, "[MATH_004] is small. Here [MATH_005] is large.", maths=("[MATH_004]", "[MATH_005]"))))
    first, *_, last = ir.blocks
    assert first.source_text.endswith("The value of [MATH_004] is small.")
    assert [m.id for m in first.inline_maths] == ["[MATH_004]"]
    assert [m.id for m in last.inline_maths] == ["[MATH_005]"]


def test_人名缩写和编号里的句点不是句末():
    ir = join_within_page(_page(0, _block(0, 0, LONG+"This was shown by"),
                                _block(0, 1, "E. Fawcett et al. Later see Eq. (3) for details. Next one.", col=1)))
    assert _texts(ir)[1] == "Next one."


def test_后段没有句末时把前段半句移过去():
    ir = join_within_page(_page(0, _block(0, 0, LONG+"Following Pynn we write"),
                                _block(0, 1, "the free energy", col=1), _block(0, 2, "F=1", col=1, kind="display_equation")))
    assert _texts(ir)[:2] == [LONG.strip(), "Following Pynn we write the free energy"]


def test_完整段落与公式前的引导句保持不变():
    page = _page(0, _block(0, 0, LONG.strip()), _block(0, 1, "a new paragraph. More.", col=1),
                 _block(0, 2, LONG+"so we can write", col=1), _block(0, 3, "E=1", col=1, kind="display_equation"),
                 _block(0, 4, "where it is small. More text.", col=1))
    assert _texts(join_within_page(page)) == _texts(page)


def test_跨页衔接两页互不重复且重新编号():
    one = _page(0, _block(0, 0, LONG+"At [MATH_001] the moment is", maths=("[MATH_001]",)))
    two = _page(1, _block(1, 0, "close to [MATH_001]. Above it nothing remains.", maths=("[MATH_001]",)))
    a, b = join_across_pages(None, one, two), join_across_pages(one, two, None)
    assert a.blocks[0].source_text == LONG+"At [MATH_001] the moment is close to [MATH_002]."
    assert [m.id for m in a.blocks[0].inline_maths] == ["[MATH_001]", "[MATH_002]"]
    assert b.blocks[0].source_text == "Above it nothing remains." and not b.blocks[0].inline_maths


def test_一段同时衔接上一页和下一页():
    one = _page(0, _block(0, 0, LONG+"The moment is"))
    two = _page(1, _block(1, 0, "small. "+LONG+"The gap is"))
    three = _page(2, _block(2, 0, "large. The end is here."))
    assert _texts(join_across_pages(one, two, three)) == [LONG+"The gap is large."]
    assert _texts(join_across_pages(two, three, None)) == ["The end is here."]


def test_没有相邻页时原样返回():
    one = _page(0, _block(0, 0, LONG+"The moment is"))
    assert _texts(join_across_pages(None, one, None)) == _texts(one)


def test_页首页码不参与衔接且方括号开头可以接上():
    one = _page(0, _block(0, 0, LONG+"A field was applied along"))
    two = _page(1, _block(1, 0, "252"), _block(1, 1, "[110] to give a single state. The results follow."))
    assert _texts(join_across_pages(None, one, two))[0].endswith("applied along [110] to give a single state.")
    assert _texts(join_across_pages(one, two, None)) == ["252", "The results follow."]


def test_未选的相邻页只借来半句补全本页():
    one = _page(0, _block(0, 0, LONG+"At [MATH_001] the moment is", maths=("[MATH_001]",)))
    two = _page(1, _block(1, 0, "close to [MATH_001]. Above it nothing remains.", maths=("[MATH_001]",)))
    # 只译第一页：借来下一页的半句。
    assert _texts(join_across_pages(None, one, two, borrow_after=True)) == [
        LONG+"At [MATH_001] the moment is close to [MATH_002]."]
    # 只译第二页：开头的半句不能丢，改为借来上一页的前半句。
    assert _texts(join_across_pages(one, two, None, borrow_before=True)) == [
        "At [MATH_002] the moment is close to [MATH_001]. Above it nothing remains."]


def test_下一页没有句末时未选页不会带走本页文字():
    one = _page(0, _block(0, 0, LONG+"Following Pynn we write"))
    two = _page(1, _block(1, 0, "the free energy"))
    assert _texts(join_across_pages(None, one, two, borrow_after=True)) == [LONG+"Following Pynn we write"]


def _placed(order, text, y, y2, *, x=50, x2=250, kind="heading", col=0):
    return ScanBlock(f"P1-B{order+1:02d}", 0, col, order, kind, (x, y, x2, y2), text, font_size_pt=9.)


def test_分成几行的编号标题并回一个标题():
    ir = join_within_page(_page(0, _placed(0, "2. Spin waves in the longitudinal", 100, 110),
                                _placed(1, "and transverse phases", 111, 121), _placed(2, "of antiferromagnetic Cr", 121, 131)))
    assert _texts(ir) == ["2. Spin waves in the longitudinal and transverse phases of antiferromagnetic Cr"]
    assert ir.blocks[0].box == (50, 100, 250, 131)


def test_相邻的两级标题和隔得远的标题不合并():
    ir = _page(0, _placed(0, "IV. THEORY", 100, 110), _placed(1, "A. Model systems", 112, 122),
               _placed(2, "Discussion of the model", 160, 170))
    assert _texts(join_within_page(ir)) == _texts(ir)


def test_句子中间切开的段落并回而完整段落保持独立():
    cut = _page(0, _placed(0, LONG+"They evaluate the square of the mag-", 100, 180, kind="paragraph"),
                _placed(1, "netic moment at zero field, by means of the equation", 168, 200, kind="paragraph"))
    assert len(join_within_page(cut).blocks) == 1
    whole = _page(0, _placed(0, LONG+"They evaluate the moment.", 100, 180, kind="paragraph"),
                  _placed(1, "next we turn to the paramagnetic phase.", 181, 200, kind="paragraph"))
    assert len(join_within_page(whole).blocks) == 2
