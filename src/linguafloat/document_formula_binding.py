"""Keep an original inline glyph attached to the word that physically owns it."""
import copy
import re


def fit_running_page_number(p,words,paragraphs):
    if p.layout_label!='abandon' or not p.box or not p.pdf_style or p.vertical: return False
    m=re.fullmatch(r'第\s*(\d+)\s*页[，,]\s*共\s*(\d+)\s*页',p.unicode or '')
    if not m:return False
    b=p.box; size=p.pdf_style.font_size or 0
    native=sorted((x,w) for w,(x,y,r,t) in words if b.x-2<=x and r<=b.x2+2 and b.y<=(t+y)/2<=b.y2)
    if ' '.join(w for _,w in native).lower()!=f'page {m[1]} of {m[2]}': return False
    left=b.x2-(len(p.unicode)+1)*size
    if size<=0 or not 0<=left<b.x or any(q is not p and q.box and q.box.x<b.x and q.box.x2>left and q.box.y<b.y2 and q.box.y2>b.y for q in paragraphs):return False
    if any(r>left and x<b.x-2 and y<b.y2 and t>b.y for _,(x,y,r,t) in words):return False
    p.box=copy.copy(b);p.box.x=left
    return True


def bind_run(symbol, native, text, prefix):
    if prefix:
        if not re.fullmatch('[α-ωΑ-Ω][-‐‑]', symbol) or not native.startswith(symbol):
            return None
        token = native[len(symbol):]
        if not re.fullmatch('(?:[A-Z][a-z]?[0-9]*)+', token):
            return None
    else:
        if not re.fullmatch('[⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+', symbol) or not native.endswith(symbol):
            return None
        token = native[:-len(symbol)]
        if not re.fullmatch('[a-zA-ZµμΩ]{1,6}', token):
            return None
    hits = list(re.finditer(r'(?<![A-Za-z0-9_])'+re.escape(token)+r'(?![A-Za-z0-9_])', text))
    if len(hits) != 1:
        return None
    index = hits[0].start() if prefix else hits[0].end()
    displaced = text[:index] if prefix else text[index:]
    if not re.search('[㐀-鿿]', displaced) or len(displaced)>60 or re.search('[。；;！？!?\n]', displaced):
        return None
    if prefix and not re.fullmatch('[㐀-鿿，、：: ,]+', displaced):
        return None
    return text[:index], text[index:]


def reverse_phase(symbol, native, before, after):
    m=re.fullmatch(re.escape(symbol)+r'((?:[A-Z][a-z]?\d*)+)(?:-(?:based|type))?',native)
    if not m:return None
    token=r'(?<![A-Za-z0-9_])'+re.escape(m[1])+r'(?![A-Za-z0-9_])'
    hits=list(re.finditer(token,before))
    if len(hits)!=1 or re.search(token,re.split(r'[。；;！？!?\n]',after,maxsplit=1)[0]):return None
    tail=before[hits[0].end():]
    if not re.fullmatch('[ 㐀-鿿]{1,16}',tail):return None
    return before[:hits[0].start()],before[hits[0].start():]


def _elided_phase_hyphens(parts, words):
    phase = re.compile(r'[\u0391-\u03a9\u03b1-\u03c9][-\u2010\u2011]')
    changes = []
    for i in range(1, len(parts)-3):
        before, first, middle, second, after = parts[i-1:i+4]
        runs = [p.pdf_same_style_unicode_characters for p in (before, middle, after)]
        if not all(runs):
            continue
        lead, join, tail = (r.unicode for r in runs)
        if (not re.search(r'[由从自]\s*$', lead) or not re.fullmatch(r'\s*相\s*(?:转变|转化|转换|转|变)为\s*', join)
                or not re.match(r'\s*相(?=[。.;；，,、）)\s]|$)', tail)):
            continue
        formulas = [p.pdf_formula for p in (first, second)]
        if any(not f or not f.box or f.pdf_form or f.pdf_curve for f in formulas):
            continue
        glyphs = [[g for g in f.pdf_character if (g.char_unicode or '').strip()] for f in formulas]
        symbols = [''.join(g.char_unicode for g in group) for group in glyphs]
        if any(not phase.fullmatch(s) for s in symbols) or any(not g.box for group in glyphs for g in group):
            continue
        a, b = symbols
        if a[0] == b[0]:
            continue
        # Require the original same-line elision, not a range or a complete chemical name.
        x = (glyphs[0][0].box.x + glyphs[0][0].box.x2) / 2
        xx = (glyphs[1][0].box.x + glyphs[1][0].box.x2) / 2
        y = (glyphs[0][0].box.y + glyphs[0][0].box.y2) / 2
        line = sorted((l, r, w) for w,(l,bot,r,top) in words if bot <= y <= top)
        starts = [j for j,(l,r,w) in enumerate(line) if l <= x <= r and w == a]
        if len(starts) != 1:
            continue
        j = starts[0]
        if j < 3 or j+2 >= len(line):
            continue
        if (' '.join(w.lower() for _,_,w in line[j-3:j-1]) not in
                {'phase change', 'phase transition', 'phase transformation'}
                or line[j-1][2].lower() != 'from' or line[j+1][2].lower() != 'to'):
            continue
        l,r,word = line[j+2]
        if not l <= xx <= r or not re.fullmatch(re.escape(b)+r'(?:[A-Z][a-z]?\d*){2,}[.,;:]?', word):
            continue
        for formula, group in zip(formulas, glyphs):
            dash = group[-1]
            formula.pdf_character = [g for g in formula.pdf_character if g is not dash]
            formula.box = copy.copy(formula.box)
            formula.box.x2 = max(g.box.x2 for g in formula.pdf_character if g.box)
        box = formulas[0].box
        changes.append(dict(kind='native_elided_phase_hyphens',word=word,box=[box.x,box.y,formulas[1].box.x2,box.y2]))
    return changes


def _word_line(words, glyph):
    x = (glyph.box.x + glyph.box.x2) / 2
    y = (glyph.box.y + glyph.box.y2) / 2
    line = sorted((l,r,t) for t,(l,b,r,h) in words if b <= y <= h)
    here = [i for i,(l,r,_) in enumerate(line) if l <= x <= r]
    return ([t for _,_,t in line], here[0]) if len(here) == 1 else ([], -1)


def _measurement_split(text, raw, line, index):
    if index < 1 or not re.fullmatch(r'\s*\(\s*[≈~]?\s*\d+(?:\.\d+)?\s*(?:pm|nm|[µμu]m|mm)\s*\)\s*', raw):
        return None
    if line[index-1].lower() not in {'layer','layers','monolayer','monolayers'}:
        return None
    compact = re.sub(r'\s+', '', raw)
    if not any(''.join(line[index:end]).rstrip(',.;') == compact for end in range(index+1,min(index+6,len(line)+1))):
        return None
    clause = re.split(r'[。；？！]', text)[-1]
    counts = list(re.finditer(r'(?:[几数多一二两三四五六七八九十]|\d+)\s*层', clause))
    if len(counts) != 1 or not re.match(r'时(?:才|便|就|会|可)?[^，,。;；]+$', clause[counts[0].end():]):
        return None
    cut = len(text)-len(clause)+counts[0].end()
    return text[:cut], text[cut:]


_DUPLICATED_ACTION = re.compile(r'\s+进行([\u3400-\u9fff]{2,8})(在[^，。；！？,;\n]{2,42}条件下)进行(?=[，。；]|$)')


def condition_after_unit(text, source_tail):
    if not source_tail or source_tail[0].lower() != 'under':
        return text
    return _DUPLICATED_ACTION.sub(r'，\2进行\1', text, count=1)


def scoped_rate_condition(split, next_run, line, index):
    if index<0 or line[index+1:index+2]!=['under']:
        return None
    lead=re.search(r'(?:^|(?<=[，。；]))(?P<rate>以\s*([0-9.]+)\s*([^\s]+)\s+([a-zA-Z]+))$',split[0])
    source_rate=' '.join(line[max(0,index-5):index+1])
    if not lead or not re.search(r'\brate of '+re.escape(' '.join(lead.groups()[1:]))+r'[⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+$',source_rate):
        return None
    text=split[1]+next_run
    action=_DUPLICATED_ACTION.search(text)
    if not action or action.start()>=len(split[1]) or action.end()<=len(split[1]):
        return None
    return (split[0][:lead.start()]+action[2]+'，'+lead['rate'],
            text[:action.start()]+' 进行'+action[1]+text[action.end():])


def _terminal_opener(parts, raw):
    opening, closing = '([（［', ')]）］'
    stack = []
    for p in parts:
        f, run = p.pdf_formula, p.pdf_same_style_unicode_characters
        text = run.unicode if run else (''.join(g.char_unicode or '' for g in f.pdf_character) if f else '')
        for c in text:
            if c in '。！？':
                stack.clear()
            elif c in opening:
                stack.append(c)
            elif c in closing:
                if not stack or closing.index(c) % 2 != opening.index(stack.pop()) % 2:
                    return None
    opener=None
    for c in raw:
        if c in opening:
            stack.append(c)
        elif c in closing:
            if not stack or closing.index(c) % 2 != opening.index(opener:=stack.pop()) % 2:
                return None
    return opener if not stack else None


def bind_formulas(paragraph, words):
    parts=paragraph.pdf_paragraph_composition
    changes=_elided_phase_hyphens(parts, words)
    for formula_part in list(parts):
        formula=formula_part.pdf_formula
        if not formula or formula.pdf_form or formula.pdf_curve:
            continue
        glyphs=[c for c in formula.pdf_character if (c.char_unicode or '').strip()]
        if not glyphs or any(not c.box for c in glyphs):
            continue
        symbol=''.join(c.char_unicode for c in glyphs)
        index=next(i for i,p in enumerate(parts) if p is formula_part)
        raw=''.join(g.char_unicode or '' for g in formula.pdf_character)
        after=parts[index+1].pdf_same_style_unicode_characters if index+1<len(parts) else None
        if after and re.fullmatch(r'\s*\[[\d\s,–−-]+\]\s*,\s*', raw) and re.match(r'\s*。', after.unicode):
            comma = glyphs[-1]
            if comma.char_unicode == ',':
                formula.pdf_character = [g for g in formula.pdf_character if g is not comma]
                formula.box = copy.copy(formula.box)
                formula.box.x2 = glyphs[-2].box.x2
                changes.append(dict(kind='citation_before_sentence_end',box=[formula.box.x,formula.box.y,formula.box.x2,formula.box.y2]))
                continue
        if after and raw.rstrip().endswith(')') and (repeated:=re.match(r'^\s*([）)])(?=[，。；、,.;])',after.unicode)):
            if opener := _terminal_opener(parts[:index],raw):
                if opener=='（' and repeated[1]=='）' and len(glyphs)>1:
                    closing=glyphs[-1]
                    formula.pdf_character=[g for g in formula.pdf_character if g is not closing]
                    formula.box=copy.copy(formula.box);formula.box.x2=glyphs[-2].box.x2
                else:
                    after.unicode=after.unicode[repeated.end():]
                changes.append(dict(kind='duplicated_closing_parenthesis',box=[formula.box.x,formula.box.y,formula.box.x2,formula.box.y2]))
                continue
        if after and re.fullmatch(r'\s*(?:\d+(?:,\d+)*|\[[\d\s,–−-]+\])\s*,\s*',raw) and after.unicode.startswith(('、','，')):
            after.unicode=after.unicode[1:];changes.append(dict(kind='duplicated_separator',box=[formula.box.x,formula.box.y,formula.box.x2,formula.box.y2]))
        if index > 0 and (before:=parts[index-1].pdf_same_style_unicode_characters) and raw.lstrip().startswith('(≈'):
            line, where = _word_line(words, glyphs[0])
            if split := _measurement_split(before.unicode, raw, line, where):
                tail = copy.deepcopy(parts[index-1])
                before.unicode, tail.pdf_same_style_unicode_characters.unicode = split
                parts.insert(index+1, tail)
                changes.append(dict(kind='native_measurement_owner',box=[formula.box.x,formula.box.y,formula.box.x2,formula.box.y2]))
                continue
        # A detached lowercase identifier is not evidence of an article. Require
        # an original separately spaced article and a chemical head with its noun.
        article=re.fullmatch(r'\s*([Aa])\s+((?:[A-Z][a-z]?[0-9]*){2,}|[α-ω][-‐‑])\s*',raw)
        if article and after and re.search('[㐀-鿿]',after.unicode):
            g=glyphs[0];cx=(g.box.x+g.box.x2)/2;cy=(g.box.y+g.box.y2)/2
            native=sorted([(x,w) for w,(x,y,r,t) in words if y<cy<t and x>=g.box.x-1],key=lambda v:v[0])
            if (len(native)>=3 and native[0][1]==article[1] and abs(native[0][0]-g.box.x)<1
                    and native[1][1].startswith(article[2]) and re.fullmatch(r'(?:cap|target|layer|film|stacked|FET|device|thin|based|structure|phase|transistor|nanoscale)[.,;:]?',native[2][1],re.I)):
                keep=formula.pdf_character[raw.index(article[2]):];formula.pdf_character=keep
                formula.box=copy.copy(formula.box);formula.box.x=keep[0].box.x
                changes.append(dict(kind='native_article_before_chemical',word=article[2],box=[formula.box.x,formula.box.y,formula.box.x2,formula.box.y2]))
                glyphs=[c for c in keep if (c.char_unicode or '').strip()];symbol=''.join(c.char_unicode for c in glyphs)
        prefix=bool(re.fullmatch('[α-ωΑ-Ω][-‐‑]', symbol))
        if not prefix and not re.fullmatch('[⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+',symbol):
            continue
        neighbor=index+(1 if prefix else -1)
        if not 0<=neighbor<len(parts): continue
        owner=parts[neighbor]; run=owner.pdf_same_style_unicode_characters
        if not run: continue
        centers=[((g.box.x+g.box.x2)/2,(g.box.y+g.box.y2)/2) for g in glyphs]
        matches=[w.strip('.,;:()[]') for w,(x,y,r,t) in words if all(x<=cx<=r and y<=cy<=t for cx,cy in centers)]
        if len(matches)!=1: continue
        split=bind_run(symbol,matches[0],run.unicode,prefix)
        if prefix and not split and index>0 and (prior:=parts[index-1].pdf_same_style_unicode_characters):
            split=reverse_phase(symbol,matches[0],prior.unicode,run.unicode)
            if split:neighbor=index-1;owner=parts[neighbor]
        if not split: continue
        if prefix and re.fullmatch(r'\s*[两二]种\s*',split[0]) and index>=2:
            # An elided first compound (delta- and beta-X) shares the quantity.
            first=parts[index-2].pdf_formula;join=parts[index-1].pdf_same_style_unicode_characters
            if first and join and join.unicode.strip() in ('和','与','及'):
                other=''.join(c.char_unicode or '' for c in first.pdf_character).strip()
                if re.fullmatch('[α-ωΑ-Ω][-‐‑]',other) and len(centers)>=1:
                    cx,cy=centers[0];line=[w for w,(x,y,r,t) in sorted(words,key=lambda v:v[1][0]) if y<=cy<=t and x<=cx]
                    if len(line)>=4 and [s.lower() for s in line[-4:-1]]==['both',other.lower(),'and']:
                        lead=copy.deepcopy(owner);lead.pdf_same_style_unicode_characters.unicode=split[0]
                        run.unicode=split[1];parts.insert(index-2,lead)
                        changes.append(dict(kind='coordinate_phase_quantity',word=matches[0],box=[formula.box.x,formula.box.y,formula.box.x2,formula.box.y2]));continue
        left=copy.deepcopy(owner); right=copy.deepcopy(owner)
        if not prefix and after:
            line, where = _word_line(words, glyphs[0])
            scoped=scoped_rate_condition(split,after.unicode,line,where)
            fixed = scoped[1] if scoped else condition_after_unit(split[1]+after.unicode, line[where+1:] if where>=0 else [])
            if scoped or fixed != split[1]+after.unicode:
                # Keep the condition and action in one prose run after the unit.
                split = scoped[0] if scoped else split[0], ''
                after.unicode = fixed
        left.pdf_same_style_unicode_characters.unicode,right.pdf_same_style_unicode_characters.unicode=split
        parts[min(index,neighbor):max(index,neighbor)+1]=[left,formula_part,right]
        changes.append(dict(kind='native_formula_binding',word=matches[0],box=[formula.box.x,formula.box.y,formula.box.x2,formula.box.y2]))
    return changes
