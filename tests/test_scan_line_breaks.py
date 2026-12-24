"""扫描重排的断行：带重音的人名不拆开，标点避头尾。"""
import pymupdf as fitz
import pytest

from linguafloat.document_scan_ir import InlineMathCrop
from linguafloat.document_scan_reflow import _CLOSING, _OPENING, _Font, _wrap

FONT = fitz.Font("china-s")


def lines(text, width, maths=(), hanging=0):
    font = _Font(FONT, None, text, [])
    return ["".join(r.text for r in line.runs) for line in _wrap(font, 10, maths, width, hanging)]


@pytest.mark.parametrize("name", ["Néel", "Ström-Olsen", "Grüneisen", "Åström", "Ne\u0301el"])
def test_带重音的人名不会从中间断开(name):
    text = f"中子散射表明铬在{name}转变处发生变化"
    for width in range(70, 200, 3):
        out = lines(text, width)
        assert "".join(out) == text
        assert any(name in line for line in out), (width, out)


@pytest.mark.parametrize("text", [
    "数据（见图七）表明，温度升高时（据文献“甲乙”），强度下降。结果一致。",
    "超声衰减和内耗[ 见图 41 和 94(a) ]。含量为 4.1 at. % 的样品（ 见表 ）。",
])
def test_标点不落在行首且起始括号不落在行尾(text):
    for width in range(60, 200, 3):
        out = lines(text, width)
        assert "".join(out).replace(" ", "") == text.replace(" ", "")
        assert not any(line[0] in _CLOSING for line in out[1:]), (width, out)
        assert not any(line.rstrip()[-1:] in _OPENING for line in out[:-1]), (width, out)


def test_公式裁图后的句号跟着公式换行():
    math = InlineMathCrop("[MATH_001]", (0, 0, 30, 10), 30, 10, 2, b"", "T_N")
    text = "温度逐渐接近相变点[MATH_001]。"
    for width in range(60, 160, 3):
        out = lines(text, width, [math])
        assert "".join(out) == text
        assert not any(line.startswith("。") for line in out), (width, out)


def test_整行放不下的长串照旧逐字排且不超宽():
    text = "x"*80+"。。。"
    out = lines(text, 50)
    assert "".join(out) == text
    font = _Font(FONT, None, text, [])
    assert all(font.width(line, 10) <= 50 for line in out)
