"""Conservative source-anchored repairs across mutable text and native formulas."""
import re


def plotted_math_lines(page):
    """Read printed glyphs even when the copy layer substitutes an accessibility ID."""
    height = page.rect.height
    rows = []
    for span in page.get_texttrace():
        if span['type'] not in (0, 1) or span['opacity'] < .5 or span['dir'][0] < .99:
            continue
        a,b,c,d = span['bbox']
        text = ''.join(chr(g[0]) for g in span['chars'])
        if not text:
            continue
        if rows and abs((b+d)/2-rows[-1][2]) < 5 and -1 < a-rows[-1][1][2] < 12:
            prev,(l,r,x,y),middle = rows[-1]
            rows[-1] = prev+text,(l,min(r,b),max(x,c),max(y,d)),middle
        else:
            rows.append((text,(a,b,c,d),(b+d)/2))
    return [(t,(l,height-b,r,height-a)) for t,(l,a,r,b),_ in rows if t.strip()]


def plot_base_evidence(lines):
    atom = r'[A-Za-z\u0391-\u03c9]{2,5}'
    definition = re.compile(r'\(([\u0391-\u03a9\u03b1-\u03c9])('+atom+r')\)1/([A-Za-z])=[A-Za-z]\(\2[\u2212-]')
    plot = re.compile(r'(?P<pair>\(\?(?P<var>'+atom+r')\)(?P<a>1/2|2)and\(\?(?P=var)\)(?P<b>1/2|2))wereplotted(?:against|versus)(?P=var)(?=[.,;:])')
    compact = [(re.sub(r'\s+','',t), b) for t,b in lines]
    witnesses = [(m[1],m[2],text,box) for text,box in compact if (m:=definition.search(text))]
    result = []
    for text, box in compact:
        m = plot.search(text)
        if not m or m['a']==m['b']:
            continue
        candidates = [(symbol,equation) for symbol,var,equation,b in witnesses if var==m['var'] and b[1] > box[3]]
        if len(candidates)==1:
            symbol, equation = candidates[0]
            result.append(dict(symbol=symbol, variable=m['var'], powers=[m['a'],m['b']], equation=equation, box=list(box)))
    return result


def restore_plot_bases(p, evidence):
    if not p.box:
        return []
    frame = p.box
    hits = [e for e in evidence if frame.x-3 <= e['box'][0] and e['box'][2] <= frame.x2+3
            and frame.y-2 <= (e['box'][1]+e['box'][3])/2 <= frame.y2+2]
    if len(hits)!=1:
        return []
    e = hits[0]; parts = p.pdf_paragraph_composition; matches=[]
    for left,right in zip(parts,parts[1:]):
        run,formula=left.pdf_same_style_unicode_characters,right.pdf_formula
        if not run or not formula or formula.pdf_form or formula.pdf_curve:
            continue
        suffix=re.search(r'\(\?(?=\s*$)',run.unicode)
        native = ''.join(g.char_unicode or '' for g in formula.pdf_character)
        power = re.fullmatch(re.escape(e['variable'])+r'\)(1/2|2)',re.sub(r'\s+','',native))
        if suffix and power:
            matches.append((run,suffix.start()+1,power[1]))
    if [power for _,_,power in matches] != e['powers']:
        return []
    for run,index,_ in matches:
        run.unicode=run.unicode[:index]+e['symbol']+run.unicode[index+1:]
    return [dict(e,kind='source_plot_base_reconstruction',box=[frame.x,frame.y,frame.x2,frame.y2])]


def terminology(source, text):
    for src, other, target, corrected in (
        (r'optical spectroscopy', r'\bspectroscopy\b', r'(?<!光学)光谱分析', '光学光谱分析'),
        (r'polymorphic (?:changes?|transitions?)', r'\bpolymorphic (?:changes?|transitions?|properties|characteristics)\b', '多晶型特性', '多晶型转变'),
    ):
        count=len(re.findall(r'\b'+src+r'\b',source,re.I))
        if count and count==len(re.findall(other,source,re.I))==len(re.findall(target,text)):
            text=re.sub(target,corrected,text)
    deposited=r'\bas[-‐‑]deposited\b'
    if (len(re.findall(deposited,source,re.I))==len(re.findall('沉积态|未经退火的',text))
            and not re.search(r'\b(?:unannealed|(?:no|without)\s+annealing|not\s+annealed)\b',source,re.I)):
        text=text.replace('未经退火的','沉积态的')
    for en, zh in [('transmittance','透射'),('reflectance','反射'),('absorption','吸收')]:
        for nouns, noun in [('films','薄膜'),('samples','样品'),('solutions','溶液')]:
            src=rf'\b(?:obtained|acquired) {en} spectra of (?:the )?{nouns}\b'
            wrong=f'所得{noun}的{zh}光谱'
            if len(re.findall(src,source,re.I)) == text.count(wrong) == 1:
                text=text.replace(wrong,f'所得的{noun}{zh}光谱',1)
    return text


def demonstration_scope(source, before, phase, after):
    """Bind scale to the demonstrated device, not to an added operation claim."""
    phase = re.sub(r'^[Aa]\s+', '', phase)
    if not re.fullmatch(r'[\u0391-\u03a9\u03b1-\u03c9][-\u2010\u2011]',phase) or not re.search(r'首次(?:展示|演示|实现)了\s*$',before):
        return None
    m = re.match(r'\s*(?P<material>(?:[A-Z][a-z]?\d*){2,})\s*基\s*(?P<device>FET|TFT|MOSFET)\s*在(?P<scale>纳米|微米)尺度下的工作特性(?=[（(，。；]|$)',after)
    if not m:
        return None
    scale = 'nanoscale' if m['scale']=='纳米' else 'microscale'
    entity = re.escape(phase+m['material'])
    if len(re.findall(r'\bfirst demonstration of (?:a|an|the) '+entity+r'[-\u2010\u2011]based '+m['device']+r' at (?:the )?'+scale+r'\b',source)) != 1:
        return None
    return f'{m["material"]}基{m["scale"]}尺度{m["device"]}'+after[m.end():]


def device_relation(source, before, after):
    for eng,cn in [('diodes?', '二极管'),('transistors?', '晶体管'),('devices?', '器件')]:
        m=re.search(r'基于\s*((?:[pn][-–][pn]\s*)?'+cn+r')的\s*$',before,re.I)
        if (m and len(re.findall(r'\b'+eng+r' based on\b',source,re.I))==1
                and re.match(r'[^。；，]{1,45}?的\s*'+re.escape(m[1]),after)):
            return before[:m.start()]+'基于'


def trailing_condition(source, text, last):
    num=r'\d+(?:\.\d+)?'; approx=re.fullmatch(r'\s*[≈~]\s*('+num+r')\s*',last)
    if not approx:return None
    for en,cn in [('drain voltages?', '漏极电压'),('gate voltages?', '栅极电压'),('temperatures?', '温度'),('pressures?', '压力')]:
        for degree,zh in [('lower','较低'),('higher','较高')]:
            end=r'\band\s+[≈~]\s*'+re.escape(approx[1])+r'\s+at '+degree+' '+en+r'\s*[.;]'
            m=re.search(end,source,re.I)
            if not m or not re.search(num+r'\s*\([^()]+\)\s*,\s*'+num+r'\s*\([^()]+\)\s*,?\s*$',source[:m.start()]):continue
            hit=list(re.finditer(r'在'+zh+'的?'+cn+r'下(?=[，,][^。；，]{1,18}分别[^。；，]*\d+\.?$)',text))
            if len(hit)==1:
                x=hit[0];return text[:x.start()]+text[x.end()+1:],x[0]


def native_text(part):
    run=part.pdf_same_style_unicode_characters
    if run:return run.unicode
    from linguafloat.document_scientific import composition_chars
    return ''.join(c.char_unicode or '' for c in composition_chars(part))


def affirmed_unity(source,symbol,text):
    if not re.fullmatch(r'[a-zA-Zα-ω][a-zA-Zα-ω₀-₉ᵢ]{0,4}',symbol):return None
    hits=list(re.finditer(r'\byields?\s+'+re.escape(symbol)+r'\s+as unity\b',source))
    if len(hits)!=1:return None
    clause=re.split(r'[.!?;]',source[:hits[0].start()])[-1]
    if re.search(r'\b(?:no|not|never|cannot|if|whether|unless|may|might|could|would|doesn.t)\b',clause,re.I):return None
    if re.match(r'^\s*(?:作为|为)(?:一个)?无量纲值(?=[，,。；;])',text):
        return re.sub(r'^(\s*)(?:作为|为)(?:一个)?无量纲值',r'\1为一',text,count=1)


def nested_measurement_opener(source, before, formula, after):
    head=re.fullmatch(r'\s*((?:[A-Za-z][A-Za-z0-9]*[-−][A-Za-z][A-Za-z0-9]*\s+)?\([~≈]\s*\d+)',formula)
    tail=re.match(r'^(\.\d+\s+eV)[)）](?![)）])',after)
    if not head or not tail:
        return None
    opens=before.count('（')+before.count('(')-before.count('）')-before.count(')')
    if opens not in (0,1) or (opens==1 and not before.endswith(('（','('))):return None
    candidate=re.sub(r'\s+','',head[1]+tail[1]+')')
    if re.sub(r'\s+','',source).count(candidate)!=1:return None
    fixed=(before[:-1] if opens else before,tail[1]+')'+after[tail.end():])
    return fixed if fixed!=(before,after) else None


def redundant_fabrication(source,runs,native):
    if not runs[0].endswith('制备了以下堆叠结构：') or len(re.findall(r'\bfabricated\b',source,re.I))!=1:
        return None
    m,n=re.fullmatch(r'\s*([\w/]+)\s*(?:和|及|与)\s*',runs[1]),re.match(r'\s*([\w/]+)\s+制备完成(?=。)',runs[2])
    if not m or not n:return None
    materials=[p.strip()+suffix[1] for p,suffix in zip(native,(m,n))]
    if not all('/' in s for s in materials):return None
    original=r'\bstacked structures of '+re.escape(materials[0])+r' and '+re.escape(materials[1])+r' were fabricated\b'
    if len(re.findall(original,source,re.I))==1:
        return runs[2][:n.end(1)]+runs[2][n.end():]


def caption_layer_scope(source,text):
    matches=re.findall(r'\bon the ((?:[A-Z][a-z]?\d*){2,}) layers\b',source)
    if len(matches)!=1:return text
    material=re.escape(matches[0]);target=r'在(\s*'+material+r'\s*层上)'
    if len(re.findall(r'\b'+material+r' layers?\b',source))==1 and len(re.findall(target,text))==1:
        return re.sub(target,r'在这些\1',text)
    return text


def repair_prose(p,words):
    b=p.box
    if not b:return []
    source=' '.join(w for w,(x,y,r,t) in words if b.x-1<=(x+r)/2<=b.x2+1 and b.y-1<=(y+t)/2<=b.y2+1)
    parts=p.pdf_paragraph_composition; changes=[]
    def note(kind):changes.append(dict(kind=kind,box=[b.x,b.y,b.x2,b.y2]))
    runs=[c.pdf_same_style_unicode_characters for c in parts if c.pdf_same_style_unicode_characters]
    # Match counts across the paragraph, not once per run.
    text=terminology(source,'\ufffc'.join(r.unicode for r in runs))
    if getattr(p,'layout_label','') in {'figure_caption','table_caption'}:
        scoped=caption_layer_scope(source,text)
        if scoped!=text:text=scoped;note('source_definite_plural')
    texts=text.split('\ufffc')
    if len(texts)==len(runs):
        for r,t in zip(runs,texts):
            if r.unicode!=t:r.unicode=t;note('source_terminology')
    for i in range(len(parts)-2):
        a,f,c=parts[i:i+3];left=a.pdf_same_style_unicode_characters;right=c.pdf_same_style_unicode_characters
        if not left or not f.pdf_formula or not right:continue
        material=native_text(f).strip()
        if not f.pdf_formula.pdf_curve and not f.pdf_formula.pdf_form:
            fixed=nested_measurement_opener(source,left.unicode,material,right.unicode)
            if fixed is not None:left.unicode,right.unicode=fixed;note('source_delimiter_ownership')
            if i+4<len(parts) and (second:=parts[i+3].pdf_formula) and not second.pdf_curve and not second.pdf_form and (tail:=parts[i+4].pdf_same_style_unicode_characters):
                fixed=redundant_fabrication(source,(left.unicode,right.unicode,tail.unicode),(material,native_text(parts[i+3])))
                if fixed is not None:tail.unicode=fixed;note('source_duplicate_action')
        unity=affirmed_unity(source,material,right.unicode)
        if unity is not None and sum(native_text(part).strip()==material and j+1<len(parts) and parts[j+1].pdf_same_style_unicode_characters is not None and affirmed_unity(source,material,native_text(parts[j+1])) is not None for j,part in enumerate(parts) if part.pdf_formula)==1:
            right.unicode=unity;note('source_affirmed_unity')
        if re.search(r'[A-Z][a-z]?',material) and not f.pdf_formula.pdf_curve and not f.pdf_formula.pdf_form:
            fixed=device_relation(source,left.unicode,right.unicode)
            if fixed is not None:left.unicode=fixed;note('source_device_relation')
        if not f.pdf_formula.pdf_curve and not f.pdf_formula.pdf_form:
            fixed=demonstration_scope(source,left.unicode,material,right.unicode)
            if fixed is not None:right.unicode=fixed;note('source_demonstration_scope')
        for j in range(i+2,min(i+12,len(parts)-1)):
            join=parts[j].pdf_same_style_unicode_characters
            if not join or join.unicode.strip() not in ('和','及','以及') or not parts[j+1].pdf_formula:continue
            result=trailing_condition(source,left.unicode,native_text(parts[j+1]))
            if result:
                # Check the compared list itself, not just the last number.
                fragment=''.join(native_text(part) for part in parts[i:j]); values=re.findall(r'\d+\.\d+(?=\s*\()',fragment)
                if len(values)!=2 or not re.search(re.escape(values[0])+r'\s*\([^()]*\),\s*'+re.escape(values[1])+r'\s*\([^()]*\),?\s*and\s*[≈~]',source,re.I):continue
                left.unicode,condition=result;join.unicode='，而'+condition+'为';note('source_condition_scope')
    if changes:p.unicode=''.join(map(native_text,parts))
    return changes


def bind_decimal_prefixes(p,words,characters):
    from linguafloat.document_geometry import union

    changes=[]
    for left,right in zip(p.pdf_paragraph_composition,p.pdf_paragraph_composition[1:]):
        run,formula=left.pdf_same_style_unicode_characters,right.pdf_formula
        if not run or not formula or formula.pdf_form or formula.pdf_curve:
            continue
        ending=re.search(r'(?<![0-9A-Za-z_.])([0-9]{1,7}\.)$',run.unicode)
        glyphs=[g for g in formula.pdf_character if (g.char_unicode or '').strip()]
        if not ending or not glyphs or not glyphs[0].box:
            continue
        head=re.match(r'\s*([0-9]{1,10})(?=$|[\s\u00d7])',''.join(g.char_unicode or '' for g in formula.pdf_character))
        if not head:
            continue
        b=glyphs[0].box; cx,cy=(b.x+b.x2)/2,(b.y+b.y2)/2
        number=ending[1]+head[1]
        hits=[(word,box) for word,box in words if box[0]<=cx<=box[2] and box[1]<=cy<=box[3]
              and re.match(re.escape(number)+r'(?![0-9A-Za-z_.])',word.lstrip('([{'))]
        if len(hits)!=1:
            continue
        word,(x0,y0,_,y1)=hits[0]
        prefix=sorted((g for g in characters if g.xobj_id==p.xobj_id and g.box and (g.char_unicode or '').strip()
                       and x0-.2<=(g.box.x+g.box.x2)/2<b.x and y0<=((g.box.y+g.box.y2)/2)<=y1
                       and abs(g.box.y-b.y)<.6 and g.box.x2<=b.x+.15),key=lambda g:g.box.x)
        start=ending.start()
        want_open=start>0 and run.unicode[start-1] in '(（' and word.startswith('(')
        raw_prefix=''.join(g.char_unicode for g in prefix)
        if want_open and raw_prefix=='('+ending[1]:
            start-=1
        elif raw_prefix!=ending[1]:
            continue
        if (not prefix or abs(prefix[-1].box.x2-b.x)>.55
                or any(abs(a.box.x2-c.box.x)>.55 for a,c in zip(prefix,prefix[1:]))):
            continue
        run.unicode=run.unicode[:start]
        formula.pdf_character=[*prefix,*formula.pdf_character]
        formula.box=union([formula.box,*[g.box for g in prefix]])
        changes.append(dict(kind='source_decimal_prefix',value=number))
    return changes


def bind_native_pairs(p,words,characters):
    from linguafloat.document_geometry import union
    import copy
    parts=p.pdf_paragraph_composition;changes=[]
    for i in range(len(parts)-3,-1,-1):
        a,m,b=parts[i:i+3]; fa,fb=a.pdf_formula,b.pdf_formula; run=m.pdf_same_style_unicode_characters
        if not (fa and fb and run) or any(f.pdf_curve or f.pdf_form for f in (fa,fb)):continue
        ca=[c for c in fa.pdf_character if (c.char_unicode or '').strip()];cb=[c for c in fb.pdf_character if (c.char_unicode or '').strip()]
        if not ca or not cb or any(not c.box for c in ca+cb):continue
        l,r=ca[-1].box,cb[0].box
        def contains(box,c):
            x,y,t,u=box;g=c.box;return x-.3<=(g.x+g.x2)/2<=t+.3 and y-.3<=(g.y+g.y2)/2<=u+.3
        owners=[w for w,box in words if contains(box,ca[-1]) and contains(box,cb[0])]
        if len(owners)!=1:continue
        w=owners[0];left=native_text(a).strip();right=native_text(b).strip()
        if (re.fullmatch('[α-ωΑ-Ω][-‐‑]',left) and re.fullmatch('[-‐‑][α-ωΑ-Ω]',right) and w==left+'to'+right
                and run.unicode.strip() in ('相向','相到','向','到') and all(contains(next(box for word,box in words if word==w and contains(box,ca[-1])),c) for c in ca+cb)):
            for f,c in ((fa,ca[0]),(fb,cb[-1])):
                f.pdf_character=[c];f.box=copy.copy(c.box)
            changes.append(dict(kind='native_phase_transition'))
        elif (run.unicode=='.' and re.search(r'\d$',left) and re.match(r'\d+',right) and abs(l.y-r.y)<.8
              and re.search(re.escape(re.search(r'\d+$',left)[0]+'.'+re.match(r'\d+',right)[0]),w)):
            dots=[c for c in characters if c.char_unicode=='.' and c.box and c.xobj_id==p.xobj_id and abs(c.box.x-l.x2)<.6 and abs(c.box.x2-r.x)<.6 and abs(c.box.y-l.y)<1]
            if len(dots)!=1:continue
            # Keep the original decimal point's glyph/font and the original spacing.
            fa.pdf_character=[*fa.pdf_character,dots[0],*fb.pdf_character];fa.box=union([fa.box,fb.box]);del parts[i+1:i+3]
            changes.append(dict(kind='native_decimal_group'))
    return changes


_RESISTIVITY_TAIL = r'\s*[ΩΩ]\s*{dot}\s*cm\s*,\s*([np])[-‐‑]type\s*,\s*(\d+(?:\.\d+)?)\s*[μµ]m\s*\)'
_RESISTIVITY_HEAD = r'\(\s*([<>≤≥])\s*'
_RESISTIVITY = re.compile(_RESISTIVITY_HEAD+r'(\d+\.\d+)'+_RESISTIVITY_TAIL.format(dot=r'[·∙・⋅]'))
_DAMAGED_RESISTIVITY = re.compile(_RESISTIVITY_HEAD+r'(\d+\.\d+)\s+(\d+)'+_RESISTIVITY_TAIL.format(dot=r'([^\x00-\x7f\s])'))


def resistivity_witnesses(pages):
    from collections import Counter

    witnessed=Counter()
    for words in pages:
        witnessed.update(set(_RESISTIVITY.findall(' '.join(w for w,_ in words))))
    return witnessed


def repair_doped_resistivity(p,words,witnesses):
    import copy
    import unicodedata

    if not p.box or not witnesses:return []
    b=p.box
    src=' '.join(w for w,(x,y,r,t) in words if b.x-1<=(x+r)/2<=b.x2+1 and b.y-1<=(y+t)/2<=b.y2+1)
    hits=_DAMAGED_RESISTIVITY.findall(src)
    if len(hits)!=1:return []
    op,whole,tail,unknown,carrier,thickness=hits[0]
    if unicodedata.category(unknown)!='Lo':return []
    key=(op,whole+tail,carrier,thickness)
    if witnesses.get(key,0)<2 or any(k[:2]==key[:2] and k!=key for k in witnesses):return []
    parts=p.pdf_paragraph_composition; candidates=[]
    integer,fraction=whole.split('.')
    for i in range(len(parts)-4):
        a,sep,c,doping,e=parts[i:i+5]
        if any(not f.pdf_formula or f.pdf_formula.pdf_curve or f.pdf_formula.pdf_form for f in (a,c,e)):continue
        if not sep.pdf_same_style_unicode_characters or native_text(sep).strip() not in ('.','、','，'):continue
        if not doping.pdf_same_style_unicode_characters or not re.fullmatch(r'[（(]?\s*'+carrier+r'\s*型\s*[）)]?',native_text(doping).strip()):continue
        if (re.sub(r'\s+','',native_text(a))=='('+op+integer
            and re.fullmatch(re.escape(fraction)+r'\s+'+re.escape(tail)+r'[ΩΩ]'+re.escape(unknown)+r'cm',native_text(c).strip())
            and re.fullmatch(re.escape(thickness)+r'\s*[μµ]m\s*\)',native_text(e).strip())):
            candidates.append((i,doping))
    if len(candidates)!=1:return []
    i,template=candidates[0]
    restored=copy.deepcopy(template)
    restored.pdf_same_style_unicode_characters.unicode=f' ({op} {whole}{tail} Ω·cm，{carrier} 型，{thickness} μm) '
    parts[i:i+5]=[restored]
    return [dict(kind='corroborated_resistivity',value=whole+tail,witness_pages=witnesses[key])]


def repair_fragments(paragraph, words, characters, witnesses=None):
    # The partial decimal is not a standalone number when source witnesses agree.
    changes=repair_doped_resistivity(paragraph,words,witnesses)
    changes.extend(bind_native_pairs(paragraph,words,characters))
    # Scope is resolved before taking numeral prefixes out of the mutable prose.
    changes.extend(repair_prose(paragraph,words))
    changes.extend(bind_decimal_prefixes(paragraph,words,characters))
    return changes
