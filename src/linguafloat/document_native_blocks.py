"""Repair conflicting layout boxes only when native text proves their ownership."""
import copy
import re

from linguafloat.document_geometry import box_of, owns, union, source_style


def plans(page):
    import pymupdf
    from babeldoc.format.pdf.document_il import Box
    h=page.rect.height
    def box(rect):
        x,y,x2,y2=rect
        return Box(x,h-y2,x2,h-y)
    out=[]
    for b in page.get_text('dict',flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)['blocks']:
        lines=b.get('lines',[])
        if len(lines)<2 or any(l['dir']!=(1,0) for l in lines):continue
        text=[''.join(s['text'] for s in l['spans']).strip() for l in lines]
        title=re.compile(r'^(?:Fig(?:ure)?\.?|Table|图|表)\s*\d+\b',re.I)
        if (title.match(text[0]) and not any(title.match(t) for t in text[1:])
                and all(right['bbox'][1]>left['bbox'][1]+1 for left,right in zip(lines,lines[1:]))):
            out.append(('caption',box(b['bbox']),[]));continue
        if not all(s['flags']&16 for s in lines[0]['spans'] if s['text'].strip()):continue
        if len(lines)==2 and re.search(r'https?://',text[1]) and len(text[1].split())>=5:
            out.append(('linked',box(b['bbox']),[(text[i],box(l['bbox'])) for i,l in enumerate(lines)]));continue
        anchors=[]
        for l in lines[1:]:
            spans=l['spans'];first=spans[0]
            if len(spans)>1 and re.fullmatch(r'[1-9]\d?',first['text']) and first['size']<spans[1]['size']*.86:
                anchors.append((int(first['text']),box(first['bbox']),box(l['bbox'])))
        if len(anchors)>=2 and [a[0] for a in anchors]==list(range(1,len(anchors)+1)) and all(abs(a[1].x-anchors[0][1].x)<2 for a in anchors):
            out.append(('numbered',box(b['bbox']),anchors))
    return out


def members(page,frame,roles):
    def inside(b):return (b and frame.x-1.5<=b.x<=b.x2<=frame.x2+1.5 and frame.y-2<=b.y<=b.y2<=frame.y2+2)
    group=[p for p in page.pdf_paragraph if inside(p.box)]
    return group if group and all(p.layout_label in roles and p.xobj_id==group[0].xobj_id for p in group) else []


def repair_linked_rows(page,regions):
    from babeldoc.format.pdf.document_il import PdfParagraphComposition as Part, PdfLine
    from linguafloat.document_scientific import composition_chars
    changes=[]
    for kind,frame,rows in regions:
        if kind!='linked':continue
        group=members(page,frame,{'title','plain text'})
        if len(group)<=2:continue
        buckets=[[],[]];safe=True
        for p in group:
            for part in p.pdf_paragraph_composition:
                chars=composition_chars(part)
                if not chars or part.pdf_formula or part.pdf_same_style_unicode_characters:
                    safe=False;break
                for c in chars:
                    if not (c.char_unicode or '').strip():continue
                    hits=[i for i,(_,b) in enumerate(rows) if owns(b,c)]
                    if len(hits)!=1:safe=False;break
                    buckets[hits[0]].append(c)
        rebuilt=[]
        for i,((text,b),chars) in enumerate(zip(rows,buckets)):
            chars.sort(key=lambda c:box_of(c).x)
            if not safe or ''.join(c.char_unicode for c in chars)!=''.join(text.split()):break
            # Reinsert only the original spaces from the source line. The native
            # glyphs carry the font, colour and link positions into BabelDOC.
            from babeldoc.format.pdf.document_il.utils.layout_helper import add_space_dummy_chars
            p=copy.copy(group[0]);p.layout_label=('title','plain text')[i];p.box=b;p.first_line_indent=False
            p.pdf_paragraph_composition=[Part(pdf_line=PdfLine(box=b,pdf_character=chars))];p.unicode=text
            orders=[c.render_order for c in chars if c.render_order is not None]
            if orders:p.render_order=min(orders)
            p.pdf_style=source_style(p.pdf_paragraph_composition,p.pdf_style);add_space_dummy_chars(p);rebuilt.append(p)
        if len(rebuilt)==2:
            replace(page,group,rebuilt);changes.append(dict(kind='native_linked_rows',count=len(group)))
    return changes


def replace(page,old,new):
    ids={id(p) for p in old};i=next(i for i,p in enumerate(page.pdf_paragraph) if id(p) in ids)
    page.pdf_paragraph[:]=[p for p in page.pdf_paragraph if id(p) not in ids];page.pdf_paragraph[i:i]=new


def join_dependent_clause(left, right, source_left, source_right):
    """Restore an attributive, not an independent assertion, across a page break."""
    if not re.search(r'\b[a-z]+(?:-[a-z]+)*-dependent\s*$',source_left):return False
    if not re.match(r'^[a-z][a-z -]{4,100},\s+(?:demonstrating|indicating|showing)\b',source_right):return False
    if not left.pdf_paragraph_composition or not right.pdf_paragraph_composition:return False
    a=left.pdf_paragraph_composition[-1].pdf_same_style_unicode_characters
    b=right.pdf_paragraph_composition[0].pdf_same_style_unicode_characters
    if not a or not b:return False
    suffix=re.search(r'(?<=(?:显示|表现)出)对([㐀-鿿]{2,12})的依赖性$',a.unicode)
    next_clause=re.match(r'^([㐀-鿿]{2,35})表明[，,]',b.unicode)
    if not suffix or not next_clause:return False
    closing=re.escape(suffix[0])+r'(?=(?:</style>)*$)'
    if not re.search(closing,left.unicode) or right.unicode.count(next_clause[0])!=1:return False
    tail='依赖于'+suffix[1]+'的';head=next_clause[1]+'，这表明，'
    a.unicode=a.unicode[:suffix.start()]+tail;b.unicode=head+b.unicode[next_clause.end():]
    left.unicode=re.sub(closing,tail,left.unicode);right.unicode=right.unicode.replace(next_clause[0],head,1)
    return True


def bind_adjacent_pages(pages,sources,failed):
    count=0
    for x,y in zip(pages,pages[1:]):
        if y.page_number!=x.page_number+1:continue
        def body(page):
            return [p for p in page.pdf_paragraph if p.box and p.layout_label=='plain text' and id(p) in sources and sources[id(p)][1].strip()]
        a,b=body(x),body(y)
        if not a or not b:continue
        left=min(a,key=lambda p:p.box.y);right=max(b,key=lambda p:p.box.y2)
        if (id(left) in failed or id(right) in failed or abs(left.box.x-right.box.x)>2
                or abs(left.box.x2-right.box.x2)>8):continue
        count+=join_dependent_clause(left,right,sources[id(left)][1],sources[id(right)][1])
    return count


def reflow_numbered(page,regions,blocked,offsets,words=()):
    from babeldoc.format.pdf.document_il import Box, PdfParagraphComposition as Part
    from linguafloat.document_scientific import composition_chars
    changes=[]
    for kind,frame,anchors in regions:
        if kind!='numbered':continue
        group=members(page,frame,{'plain text','title'})
        if len(group)<=len(anchors)+1 or group[0].layout_label!='title' or any(id(p) in blocked for p in group):continue
        buckets=[[] for _ in range(len(anchors)+1)];index=0;valid=True
        for p in group:
            for part in p.pdf_paragraph_composition:
                chars=composition_chars(part);run=part.pdf_same_style_unicode_characters
                if len(chars)==1 and index<len(anchors):
                    number,b,_=anchors[index]
                    if chars[0].char_unicode==str(number) and owns(b,chars[0]):index+=1
                if not run and not chars:valid=False;break
                buckets[index].append((p,part))
        if not valid or index!=len(anchors) or not all(buckets):continue
        if not all(any(part.pdf_same_style_unicode_characters for _,part in bucket) for bucket in buckets):continue
        rebuilt=[]
        for i,bucket in enumerate(buckets):
            p=copy.copy(bucket[0][0]);p.first_line_indent=False;p.layout_label='plain text' if i else 'title'
            top=anchors[i-1][2].y2 if i else frame.y2
            bottom=anchors[i][2].y2 if i<len(anchors) else frame.y
            p.box=Box(frame.x,bottom,frame.x2,top)
            parts=[];literal=[]
            def flush():
                parts.extend(part for _,part in sorted(literal,key=lambda item:item[0]));literal.clear()
            for _,part in bucket:
                chars=composition_chars(part)
                # Source stream order can paint both hyphens before the digit
                # between them. Reorder only literal unstyled address tokens.
                if chars and not part.pdf_same_style_unicode_characters and not (part.pdf_formula and (part.pdf_formula.pdf_form or part.pdf_formula.pdf_curve)) and all(re.fullmatch('[-0-9]',c.char_unicode or '') for c in chars) and (literal or parts) and not part.pdf_formula:
                    literal.extend((c.box.x,Part(pdf_character=c)) for c in chars)
                else:flush();parts.append(part)
            flush()
            if i:
                # Rejoin a split compound only at its verified native hyphen.
                # Preserve romanized district names alongside the local rendering.
                names=[]; native=[]
                for word,(x,y,x2,y2) in words:
                    if frame.x-1.5<=x and x2<=frame.x2+1.5 and bottom<=(y+y2)/2<top:
                        token=word.rstrip(',;.')
                        if re.fullmatch(r'[A-Z][a-zA-Z]+-[a-z]+',token):
                            native.append((x,y,x2,y2))
                            if token.endswith(('-ku','-shi','-gun','-cho')) and token not in names:names.append(token)
                for j in range(len(parts)-2,0,-1):
                    c=parts[j].pdf_character; a=parts[j-1].pdf_same_style_unicode_characters; b=parts[j+1].pdf_same_style_unicode_characters
                    if (c and c.char_unicode=='-' and a and b and re.search('[㐀-鿿]$',a.unicode) and re.match('[㐀-鿿]',b.unicode)
                            and any(x<c.box.x<x2 and y<(c.box.y+c.box.y2)/2<y2 for x,y,x2,y2 in native)):
                        del parts[j]
                text=''.join(part.pdf_same_style_unicode_characters.unicode for part in parts if part.pdf_same_style_unicode_characters)
                names=[name for name in names if name not in text]
                if names and re.search('[㐀-鿿]',text) and parts[-1].pdf_same_style_unicode_characters:
                    last=copy.copy(parts[-1]);run=copy.copy(last.pdf_same_style_unicode_characters)
                    run.unicode=run.unicode.rstrip()+'（'+', '.join(names)+'）';last.pdf_same_style_unicode_characters=run;parts[-1]=last
            p.pdf_paragraph_composition=parts
            p.unicode=''.join(part.pdf_same_style_unicode_characters.unicode if part.pdf_same_style_unicode_characters else ''.join(c.char_unicode or '' for c in composition_chars(part)) for part in parts)
            if i:p.pdf_style=next(owner.pdf_style for owner,part in bucket if part.pdf_same_style_unicode_characters)
            p.render_order=group[0].render_order
            offsets[id(p)]=sum(len(prev.unicode)+len(prev.pdf_paragraph_composition)*4+16 for prev in rebuilt)
            rebuilt.append(p)
        replace(page,group,rebuilt);changes.append(dict(kind='native_numbered_reflow',count=len(anchors)))
    return changes


def reflow_captions(page,regions,blocked,words=()):
    changes=[]
    for kind,frame,_ in regions:
        if kind!='caption':continue
        group=members(page,frame,{'figure_caption','table_caption'})
        if len(group)<2 or any(id(p) in blocked for p in group):continue
        if len({p.layout_label for p in group})!=1:continue
        # The long suffix wraps to the left margin; only repair a real collision
        # on its first baseline, never join two side-by-side caption columns.
        first,*_,tail=group
        runtext=''.join(part.pdf_same_style_unicode_characters.unicode for part in first.pdf_paragraph_composition if part.pdf_same_style_unicode_characters)
        if not re.match(r'^\s*(?:图|表|Fig(?:ure)?\.?|Table)\s*\d+',runtext,re.I):continue
        if not first.pdf_style or not first.pdf_style.font_size:continue
        if not (tail.box.y2-tail.box.y>first.pdf_style.font_size*2 and abs(tail.box.y2-first.box.y2)<2 and tail.box.x<first.box.x2-4):continue
        if any(abs(p.box.y2-first.box.y2)>2 or p.box.y2-p.box.y>first.pdf_style.font_size*1.8 for p in group[:-1]):continue
        if any(b.box.x<a.box.x2-1 for a,b in zip(group[:-2],group[1:-1])):continue
        joint=copy.copy(first);joint.box=union([p.box for p in group]);joint.first_line_indent=False
        def translated_word_joiner(i,p):
            if not (0<i<len(group)-1 and (p.unicode or '').strip()=='-' and
                    re.search(r'[\u3400-\u9fff]$',group[i-1].unicode or '') and
                    re.match(r'[\u3400-\u9fff]',group[i+1].unicode or '')):return False
            return any(re.fullmatch('[a-z]+-[a-z]+',w) and x<p.box.x and p.box.x2<x2 and y<(p.box.y+p.box.y2)/2<y2 for w,(x,y,x2,y2) in words)
        used=[p for i,p in enumerate(group) if not translated_word_joiner(i,p)]
        joint.pdf_paragraph_composition=[part for p in used for part in p.pdf_paragraph_composition];joint.unicode=''.join(p.unicode or '' for p in used)
        replace(page,group,[joint]);changes.append(dict(kind='native_caption_reflow',count=len(group)))
    return changes
