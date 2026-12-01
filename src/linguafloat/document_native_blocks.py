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
                lift=spans[1]['origin'][1]-first['origin'][1]
                anchors.append((int(first['text']),box(first['bbox']),box(l['bbox']),lift))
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


def reflow_native_stops(page,words,lines,blocked):
    from linguafloat.document_proof_fragments import native_text
    changes=[]; old=list(page.pdf_paragraph);used=set()
    for i,(left,mark) in enumerate(zip(old,old[1:])):
        if any(id(p) in used or id(p) in blocked or not p.box or p.vertical for p in (left,mark)):continue
        if left.layout_label!='plain text' or mark.layout_label not in ('plain text','title') or left.xobj_id!=mark.xobj_id:continue
        if not left.pdf_paragraph_composition or not left.pdf_style:continue
        tail=left.pdf_paragraph_composition[-1].pdf_same_style_unicode_characters
        if not tail or not re.search('[㐀-鿿]$',tail.unicode):continue
        sep=''.join(map(native_text,mark.pdf_paragraph_composition));a,m=left.box,mark.box;size=left.pdf_style.font_size;mid=(m.y+m.y2)/2
        if sep not in ('.','-') or not size or abs(a.x2-m.x)>size*.3 or not a.y-1<=mid<=a.y2+1:continue
        ends=[w for w,(x,y,r,t) in words if x<m.x+.1 and abs(r-m.x2)<1 and y<=mid<=t];
        if len(ends)!=1:continue
        near=[q for q in lines if q[0]<=a.x+1 and abs(q[2]-m.x2)<2 and q[1]<=mid<=q[3]]
        if len(near)!=1:continue
        if sep=='.' and re.fullmatch('[a-z]{4,}\\.',ends[0]) and ends[0].lower() not in ('approx.','resp.','dept.','misc.','spec.'):
            tail.unicode+='。';left.unicode=(left.unicode or '')+'。';left.box=union([a,m]);replace(page,[mark],[]);used.add(id(mark));changes.append(dict(kind='native_sentence_stop'));continue
        if sep!='-' or not re.fullmatch('[A-Za-z]{2,}\xad',ends[0]) or i+2>=len(old):continue
        right=old[i+2];b=right.box
        if (not b or id(right) in used or id(right) in blocked or right.vertical or right.layout_label!=left.layout_label or right.layout_id!=left.layout_id
                or right.xobj_id!=left.xobj_id or right.pdf_style!=left.pdf_style or not right.pdf_paragraph_composition):continue
        head=right.pdf_paragraph_composition[0].pdf_same_style_unicode_characters
        if not head or not re.match('[㐀-鿿]',head.unicode) or not (.6*size<a.y2-b.y2<2*size and abs(a.x-b.x)<2*size):continue
        if sum(1 for w,(x,y,r,t) in words if abs(x-b.x)<2 and b.y<=(y+t)/2<=b.y2 and re.fullmatch(r'[a-z]+[.,;:]?',w))!=1:continue
        joint=union([a,m,b]);group=[left,mark,right]
        if any(p.box and all(p is not q for q in group) and p.box.x<joint.x2 and p.box.x2>joint.x and p.box.y<joint.y2 and p.box.y2>joint.y for p in page.pdf_paragraph):continue
        merged=copy.copy(left);merged.box=joint;merged.pdf_paragraph_composition=left.pdf_paragraph_composition+right.pdf_paragraph_composition;merged.unicode=''.join(map(native_text,merged.pdf_paragraph_composition))
        replace(page,group,[merged]);used.update(map(id,group));changes.append(dict(kind='native_discretionary_break'))
    return changes


def reflow_split_tokens(page,words,lines,blocked):
    """A detached punctuation glyph inside one native word can split a wrapped prose box."""
    changes=reflow_native_stops(page,words,lines,blocked)
    old=list(page.pdf_paragraph); consumed=set()
    for left,mark,right in zip(old,old[1:],old[2:]):
        group=(left,mark,right)
        if (any(id(p) in blocked or id(p) in consumed or not p.box or p.vertical for p in group)
                or left.layout_label!='plain text' or right.layout_label!=left.layout_label or left.layout_id!=right.layout_id
                or mark.layout_label not in {'title','plain text'} or len({p.xobj_id for p in group})!=1
                or not left.pdf_style or any(p.pdf_style!=left.pdf_style for p in group)):
            continue
        a,m,b=(p.box for p in group); size=left.pdf_style.font_size or 0
        if not (size>0 and 0<m.x-a.x2+1<size*.6+1 and b.y2-b.y>2*size and a.y2-a.y<1.6*size
                and abs(a.y2-b.y2)<2 and abs(a.y2-m.y2)<2 and b.x<a.x2-size and abs(a.x-b.x)<size):continue
        sep=mark.unicode or ''
        if sep not in {'.','-'}:continue
        if not all(p.pdf_paragraph_composition and all(c.pdf_same_style_unicode_characters and c.pdf_same_style_unicode_characters.pdf_style==left.pdf_style for c in p.pdf_paragraph_composition) for p in (left,right)):continue
        from linguafloat.document_scientific import composition_chars
        glyphs=[c for part in mark.pdf_paragraph_composition for c in composition_chars(part)]
        if (len(glyphs)!=1 or glyphs[0].char_unicode!=sep or glyphs[0].pdf_style!=left.pdf_style or
                any(c.pdf_formula for c in mark.pdf_paragraph_composition)):continue
        mid=(m.y+m.y2)/2
        enclosing=[w.strip(',;:()[]') for w,(x,y,x2,y2) in words if x<m.x<m.x2<x2 and y<mid<y2]
        if len(enclosing)!=1 or not re.fullmatch(r'[A-Za-z]+(?:[.-][A-Za-z]+)+\.?',enclosing[0]):continue
        if sum(x<=a.x+1 and x2>=m.x2+1 and y<mid<y2 for x,y,x2,y2 in lines)!=1:continue
        left_text=''.join(c.pdf_same_style_unicode_characters.unicode for c in left.pdf_paragraph_composition)
        right_text=''.join(c.pdf_same_style_unicode_characters.unicode for c in right.pdf_paragraph_composition)
        if not any(left_text.endswith(enclosing[0][:i]) and right_text.startswith(enclosing[0][i+1:])
                   for i,c in enumerate(enclosing[0]) if c==sep and 0<i<len(enclosing[0])-1):continue
        joint=copy.copy(left);joint.box=union([a,m,b]);joint.first_line_indent=False
        part=copy.deepcopy(left.pdf_paragraph_composition[0]);joint.unicode=left_text+sep+right_text
        part.pdf_same_style_unicode_characters.unicode=joint.unicode;joint.pdf_paragraph_composition=[part]
        replace(page,group,[joint]);consumed.update(map(id,group));changes.append(dict(kind='native_split_token_reflow',count=3))
    return changes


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
                    number,b,_=anchors[index][:3]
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
            if i and len(anchors[i-1])>3:
                number,number_box,_,lift=anchors[i-1];owner,first=bucket[0];f=first.pdf_formula
                if (f and len(f.pdf_character)==1 and f.pdf_character[0].char_unicode==str(number) and owns(number_box,f.pdf_character[0])
                        and not (f.pdf_curve or f.pdf_form) and .1<lift<f.pdf_character[0].pdf_style.font_size):
                    first=copy.copy(first);first.pdf_formula=copy.copy(f);first.pdf_formula.y_offset=lift;bucket[0]=(owner,first)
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
