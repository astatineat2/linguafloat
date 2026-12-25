"""单词被分栏或分页拆开时，把整个词交给前一段翻译，后一段不再出现残缺的半个词。"""
from __future__ import annotations

import re

_TAIL = re.compile(r"(?<![A-Za-z-])([A-Za-z]{2,})[-\u2010]$")
# 紧跟在后半个词后面的标点随整词交给前一段，否则后一段会以“：”开头。
_HEAD = re.compile(r"^([a-z]{2,})(?![A-Za-z])([,;:.]?)(?!\S)")
_HEAD_ONLY = re.compile(r"^([a-z]{2,})(?![A-Za-z])()")


def _columns_after(page, paragraph, body):
    """同页右侧栏最上面的正文段。"""
    right = [p for p in body(page) if p.box.x >= paragraph.box.x2-2]
    if right:
        left = min(p.box.x for p in right)
        return max((p for p in right if p.box.x-left < 40), key=lambda p: p.box.y2)
    return None


def find_split_words(pages):
    """返回 (段落, (位置, 半个词, 完整词))；只认栏底到下一栏或下一页栏顶的接续。"""
    def body(page):
        return [p for p in page.pdf_paragraph if p.box and not p.vertical and p.layout_label in ("plain text", "text")
                and (p.unicode or "").strip()]
    everything = " ".join(p.unicode or "" for page in pages for p in page.pdf_paragraph)
    changes = []
    for index, page in enumerate(pages):
        for paragraph in body(page):
            tail = _TAIL.search(paragraph.unicode.strip())
            if not tail or any(p is not paragraph and p.box.y2 <= paragraph.box.y+2 and
                               min(p.box.x2, paragraph.box.x2)-max(p.box.x, paragraph.box.x) > 20 for p in body(page)):
                continue
            target = _columns_after(page, paragraph, body)
            if target is None and index+1 < len(pages) and pages[index+1].page_number == page.page_number+1:
                following = body(pages[index+1])
                if following:
                    left = min(p.box.x for p in following)
                    target = max((p for p in following if p.box.x-left < 40), key=lambda p: p.box.y2)
            following = (target.unicode or "").strip() if target is not None else ""
            head = _HEAD.match(following) or _HEAD_ONLY.match(following)
            if not head:
                continue
            # 全文里出现过连写形式才去掉连字符，避免把 spin-orbit 拼成一个词。
            whole = tail[1]+head[1]
            if not re.search(rf"\b{whole}\b", everything, re.I):
                whole = tail[1]+"-"+head[1]
            changes.extend([(paragraph, ("tail", tail[0], whole+head[2])), (target, ("head", head[1]+head[2], ""))])
    return changes


def apply_split_word(value, change):
    """只改交给模型的文字，页面上的原始字形不动。"""
    if value is None or not change:
        return value
    where, part, whole = change
    text = value.unicode
    if where == "tail" and text.endswith(part):
        value.unicode = text[:-len(part)]+whole
    elif where == "head" and text.startswith(part) and re.search(r"[A-Za-z]{2,}", text[len(part):]):
        value.unicode = text[len(part):].lstrip()
    return value
