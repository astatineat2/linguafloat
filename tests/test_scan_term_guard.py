"""模型反复译错的近形术语，以及留在人名里的换行连字符。"""
import pytest

from linguafloat.document_scan_ir import ScanBlock
from linguafloat.document_scan_reflow import _Rejected, _rejoin_names, _translate_block, _unify_terms, _validate


def _block(text):
    return ScanBlock("P1-B01", 0, 0, 0, "paragraph", (0, 0, 10, 10), text)


@pytest.mark.parametrize("source,wrong,right", [
    ("They used a linearized muffin-tin-orbital method.", "他们采用线性化缀加平面波轨道方法。", "他们采用线性化松饼锡轨道方法。"),
    ("The incommensurate state is stable.", "非共格态是稳定的。", "非公度态是稳定的。"),
])
def test_误译术语被拒收(source, wrong, right):
    with pytest.raises(_Rejected, match="术语误译"):
        _validate(_block(source), wrong)
    _validate(_block(source), right)


def test_原文确有平面波时不拒收():
    _validate(_block("Both muffin-tin orbitals and augmented plane waves were used."), "同时采用了松饼锡轨道和缀加平面波。")


def test_误译后带提示重译():
    asked = []

    class Translator:
        def translate_fragment(self, text, context, *, part, validate):
            asked.append(context)
            value = "他们采用松饼锡轨道方法。" if "松饼锡" in context else "他们采用平面波方法。"
            validate(value)
            return value
    block = _block("They used the muffin-tin orbital method.")
    _translate_block(block, Translator())
    assert block.translated_text == "他们采用松饼锡轨道方法。" and len(asked) == 2


def test_人名里的换行连字符():
    source = "So-nin points out, and the de Haas-van Alphen effect in a Drude-type model"
    assert _rejoin_names(source, "So-nin 指出，Drude-type 模型的 de Haas-van Alphen 效应") == "Sonin 指出，Drude-type 模型的 de Haas-van Alphen 效应"


@pytest.mark.parametrize("source,value,wanted", [
    ("The Néel transition", "奈尔转变", "Néel 转变"),
    ("above the Néel temperature", "在尼尔温度以上，Néel 温度", "在 Néel 温度以上，Néel 温度"),
    ("B. Spin-flip transition", "B. 自旋翻转跃迁", "B. 自旋翻转转变"),
    ("an electronic transition of a molecule", "分子的电子跃迁", "分子的电子跃迁"),
    ("an electron spin flip", "自旋翻转跃迁", "自旋翻转跃迁"),
])
def test_同一术语统一写法(source, value, wanted):
    assert _unify_terms(source, value) == wanted
