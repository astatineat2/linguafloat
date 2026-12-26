"""电子版与扫描件共用的术语规则：译后统一写法，并拦住近形或近义概念的误译。"""
from __future__ import annotations

import re

# 同一术语只用一种写法：(原文, 模型用过的其他译法, 统一写法)。
UNIFIED_TERMS = (
    (r"N[ée]el", r"(?:奈尔|尼尔|奈耳|内尔)", "Néel"),
    (r"spin[- ]flip\s+transition", r"自旋翻转跃迁", "自旋翻转转变"),
    (r"alter-?\s*magnet", r"交(?:替|变)磁(?!场)", "交错磁"),
    # odd 在这里是时间反演的奇偶性，不是“奇异”。
    (r"\bodd\s+(?:\w+\s+)?spin[- ]\s*(?:current|conductivit|polari)", r"奇(?:异|数|对称)(?=(?:的)?(?:横向|纵向)?自旋(?:流|电流|电导|极化))", "奇"),
)

# 成对概念：(原文甲, 译文甲, 原文乙, 译文乙, 提示)。甲少了、乙多了，就是把甲译成了乙。
_CONFUSED_PAIRS = (
    (r"alter-?\s*magnet", r"交[错替]磁|交变磁(?!场)", r"anti-?\s*ferro-?\s*magnet|\bAFMs?\b", r"反铁磁|\bAFMs?\b",
     "altermagnet 是“交错磁体”，不是“反铁磁体”"),
    (r"\bCurie\b", r"居里|\bCurie\b", r"\bN[ée]el\b", r"奈尔|尼尔|奈耳|内尔|N[ée]el",
     "Curie temperature 是“居里温度”，不是“Néel 温度”"),
)


def _joined(source):
    """接回换行处拆开的单词，如 al- termagnetic。"""
    return re.sub(r"(?<=[A-Za-z])-\s+(?=[a-z])", "", source)


def unify_terms(source, value):
    """逐段翻译时同一术语会有几种译法，译后统一。"""
    source = _joined(source)
    for term, variants, wanted in UNIFIED_TERMS:
        if re.search(term, source, re.I):
            value = re.sub(variants, wanted, value)
            if re.match("[A-Z]", wanted):  # 西文与汉字之间留空格
                value = re.sub(rf"(?<=[\u4e00-\u9fff]){wanted}", f" {wanted}", value)
                value = re.sub(rf"{wanted}(?=[\u4e00-\u9fff])", f"{wanted} ", value)
    return value


def confused_term(source, value):
    """按次数核对成对概念；原文两者都有时，正常译文不受影响。"""
    source = _joined(source)
    count = lambda pattern, text: len(re.findall(pattern, text, re.I))
    for first, first_zh, second, second_zh, hint in _CONFUSED_PAIRS:
        # 译文里保留的英文（参考文献、缩写）也算译对。
        kept, extra = count(f"{first}|{first_zh}", value), count(f"{second}|{second_zh}", value)
        if count(first, source) > kept and extra > count(second, source):
            return hint
    return ""


_FUNCTION_WORDS = {"the", "a", "an", "of", "to", "in", "is", "are", "was", "were", "for", "with", "that", "and", "by", "on"}


def english_residue(source, value):
    """中文译文里照抄了一段原文英文短语（至少四个小写单词且含虚词）。"""
    clean = lambda s: re.sub(r"\{[vV]\d+\}|\[MATH_\d+\]|<[^<>]*>", " \ufffc ", s)
    value = clean(value)
    if not re.search(r"[\u3400-\u9fff]", value):
        return ""
    plain = " ".join(_joined(clean(source)).split())
    for match in re.finditer(r"(?<![A-Za-z-])[a-z]+(?:[ \n]+[a-z]+){3,}(?![A-Za-z-])", value):
        phrase = " ".join(match[0].split())
        if _FUNCTION_WORDS.intersection(phrase.split()) and phrase in plain:
            return phrase
    return ""


CONNECTIVES = {"although", "however", "therefore", "because", "furthermore", "moreover", "nevertheless", "whereas", "while", "since"}


def split_connective(source, value):
    """行末拆开的连词只译了后半，前半 Al- 留在译文里。"""
    for head, tail in re.findall(r"\b([A-Za-z]+)-\s+([a-z]+)", source):
        if (head+tail).lower() in CONNECTIVES and re.search(rf"(?<![A-Za-z]){head}-\s*(?=[\u3400-\u9fff])", value):
            return head+"-"
    return ""


def duplicated_et_al(source, value):
    """“等人”已经译出，却又把 et al. 原样留了一份。"""
    latin = r"\bet\s+al\b"
    kept = len(re.findall(latin, value))
    return bool(kept and not re.search(r"\b(?:others|colleagues|co-?workers)\b", source, re.I)
                and kept + value.count("等人") > len(re.findall(latin, source)))


def term_problem(source, value):
    if hint := confused_term(source, value):
        return f"术语误译：{hint}"
    if phrase := english_residue(source, value):
        return f"残留未译英文：{phrase[:80]}"
    if head := split_connective(source, value):
        return f"残留半个英文词：{head}"
    if duplicated_et_al(source, value):
        return "et al. 重复：已译“等人”时不要再保留英文"
    return ""
