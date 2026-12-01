"""Local diagnostics on the saved page, independent of translation eligibility."""
from collections import defaultdict
from itertools import zip_longest


def reference_difference(original, target):
    def indexed(text): return [(ch,i) for i,ch in enumerate(text) if not ch.isspace()]
    a,b = indexed(original),indexed(target)
    delta = [(left,right) for left,right in zip_longest(a,b,fillvalue=('',None)) if left[0]!=right[0]]
    if not delta: return None
    def excerpt(text,position):
        at=len(text) if position is None else position
        return ('…' if at>80 else '') + text[max(0,at-80):at+100] + ('…' if at+100<len(text) else '')
    if all(left[0]=='\u00ad' and right[0]=='-' for left,right in delta):
        detail=f'文献区有 {len(delta)} 处原文软连字符（U+00AD）在成品中复制为普通连字符（U+002D）；其余非空白字符一致。'
    else:
        detail='此处原文和成品的可复制文字不同，以下摘录定位到第一处差异。'
    left,right=delta[0]
    return detail,excerpt(original,left[1]),excerpt(target,right[1])


def ink_conflicts(page, panel):
    from pymupdf import Rect

    cells = defaultdict(list)
    collisions = defaultdict(list)
    mixed = []
    previous = None
    reversal = None
    outside = []
    for i, span in enumerate(page.get_texttrace()):
        if span['type'] not in (0, 1) or span['opacity'] <= .05 or span['dir'][0] < .99:
            continue
        for code, _, point, bounds in span['chars']:
            if panel.contains(point):
                size=span['size']
                if previous and abs(point[1]-previous[1])<size*.16 and point[0]<previous[0]-size:
                    reversal=(point[0],previous[0],point[1],size)
                previous=point
            if not chr(code).isalnum():
                continue
            box = Rect(bounds)
            if not panel.contains(point) or box.is_empty:
                continue
            if (box & panel).get_area() < .65 * box.get_area():
                outside.append(box)
            x, y = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
            # Compare the interiors of glyphs rather than font ascenders and
            # descenders. Ordinary adjacent lines and superscripts may touch.
            core = Rect(x-box.width*.32, y-box.height*.23, x+box.width*.32, y+box.height*.23)
            keys = [(a, b) for a in range(int(core.x0//9), int(core.x1//9)+1)
                    for b in range(int(core.y0//9), int(core.y1//9)+1)]
            matched = set()
            for key in keys:
                for j, prior_core, old_seq, old_type, prior_code in cells[key]:
                    if j == i or j in matched or (abs(old_seq-span['seqno']) <= 1 and span['type'] != old_type):
                        continue
                    if abs((prior_core.y0+prior_core.y1)/2-y) > max(2, box.height*.36):
                        continue
                    if (core & prior_core).get_area() > .35*min(core.get_area(), prior_core.get_area()):
                        collisions[j, i].append(box)
                        matched.add(j)
                        if reversal and reversal[0]-1<=point[0]<reversal[1] and abs(point[1]-reversal[2])<size*.16:
                            cross=((0x3400<=code<=0x9fff and chr(prior_code).isascii()) or
                                   (0x3400<=prior_code<=0x9fff and chr(code).isascii()))
                            mixed.append((reversal,tuple(box),tuple(prior_core),cross))
                cells[key].append((i, core, span['seqno'], span['type'],code))
    regions = defaultdict(dict)
    for boxes in collisions.values():
        for box in boxes:
            regions[int(box.y0//20)][tuple(box)] = box
    overlap = next((list(boxes.values()) for boxes in regions.values() if len(boxes) >= 4), ())
    if not overlap:
        clusters=defaultdict(dict)
        crossed=set()
        for event,box,old,cross in mixed:
            if cross: crossed.add(event)
            clusters[event].setdefault(old,box)
        overlap=next(([Rect(b) for b in hit.values()] for event,hit in clusters.items()
                      if event in crossed and len(set(hit.values()))>=2),())
    return overlap, outside, bool(cells)


def findings(source, saved, panel, reference_areas=(), *, aligned=False):
    from pymupdf import Rect

    overlap, outside, has_ink = ink_conflicts(saved, panel)
    offset = (panel.x0, panel.y0, panel.x0, panel.y0)

    def issue(kind, status, box, evidence, original='', target=''):
        return dict(kind=kind, status=status, source_page=source.number+1, pdf_page=saved.number+1,
                    box=list(box), evidence=evidence, source=original, target=target)

    if overlap:
        box = Rect(overlap[0])
        for part in overlap[1:]:
            box |= part
        yield issue('layout-overlap', 'suspected', box,
                    '不同文字绘制指令的多个字形相互覆盖；请核对重叠或重复文字。',
                    target=saved.get_textbox((box + (-12, -4, 46, 4)) & panel).strip())
    if len(outside) >= 3:
        yield issue('layout-clip', 'suspected', outside[0], '文字字形越过译文面边界，可能发生裁切。')
    if not aligned:
        return
    if reference_areas:
        links = saved.get_links()
    for area in reference_areas:
        box = Rect(area) + offset
        original = source.get_textbox(Rect(area)).strip()
        target = saved.get_textbox(box).strip()
        if original and (difference := reference_difference(original,target)):
            yield issue('layout-reference', 'confirmed', box, *difference)
        wrong = [item for item in source.get_links() if item.get('uri') and Rect(area).contains(item['from'])
                 and not any(link.get('uri') == item['uri'] and
                             ((Rect(item['from']) + offset) & link['from']).get_area() >= .7*Rect(item['from']).get_area()
                             for link in links)]
        if wrong:
            yield issue('layout-link', 'confirmed', Rect(wrong[0]['from']) + offset,
                        f'此参考文献区域有 {len(wrong)} 处原链接在对应位置缺失或目标不符。',
                        wrong[0]['uri'])
