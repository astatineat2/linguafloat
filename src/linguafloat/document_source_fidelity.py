"""Source evidence for two cases where trusting the PDF's extracted prose is unsafe."""
import hashlib
import io
import re

import pymupdf as pdf


def cropped_bibliography(page):
    """A terminal, numbered bibliography split across columns on an offset page."""
    from linguafloat.document_references import AUTHOR, NUMBER, _digital_lines, is_heading
    if page.rotation or not (page.cropbox.x0 or page.cropbox.y0) or page.number != len(page.parent)-1:
        return None
    lines=_digital_lines(page); w,h=page.rect.width,page.rect.height
    heads=[r for r in lines if is_heading(r['text']) and r['horizontal'] and r['box'][2]<w/2]
    if len(heads)!=1:return None
    head=heads[0]; columns=[]; numbers=[]
    for right in (False,True):
        rows=sorted((r for r in lines if (r['box'][0]>=w/2)==right and r['box'][1]<h*.93),key=lambda r:r['box'][1])
        starts=[i for i,r in enumerate(rows) if NUMBER.match(r['text']) and (right or r['box'][1]>head['box'][3])]
        if len(starts)<3:return None
        first=starts[0]; body=rows[first:]; box=pdf.Rect(body[0]['box']); entries=[]
        for r in body:
            text=r['text'].strip();b=pdf.Rect(r['box']);m=NUMBER.match(text)
            if not r['horizontal'] or (not right and b.x1>=w/2):return None
            if m:
                from linguafloat.document_references import LABEL
                if not AUTHOR.match(text[LABEL.match(text).end():]):return None
                numbers.append(int(next(g for g in m.groups() if g)));entries.append(text)
            else:
                if (not entries or b.x0<body[0]['box'][0]+3 or abs(r['size']-body[0]['size'])>1):return None
                entries[-1]+=' '+text
            box|=b
        if not all(re.search(r'\((?:19|20)\d\d\)',e) and re.search(r'\d+\s*[–-]\s*\d+|,\s*e\d+$',e) for e in entries):return None
        if not right:
            if first==0 or rows[first-1] is not head:return None
            box|=pdf.Rect(head['box'])
        # The guard bands must be empty of unrelated source text. They leave
        # room for type ascenders and for a reflowed final citation line.
        clip=(box+(-2,-2,2,body[-1]['size']*2)) & page.rect
        if any(clip.intersects(pdf.Rect(r['box'])) for r in lines if r not in body and (right or r is not head)):return None
        columns.append(clip)
    if numbers!=list(range(1,len(numbers)+1)) or columns[0].intersects(columns[1]):return None
    i=page.number; boxes=[list(b) for b in columns]; il=[list(b*~page.transformation_matrix) for b in columns]
    return dict(page=i,y=head['box'][1],title=head['text'],column='both',scanned=False,boxes=boxes,
                page_boxes={str(i):boxes},pdf_boxes={str(i):il},whole_pages=[],uncertain_pages=[],
                evidence='cropped-terminal-numbered-columns',policy='bibliography-only-v3')


# Verified outlines, not the misleading glyph names (comma / period).
_ANGLES={'23fe3853f2e51be09c93eb4b683262f6414e864ffdcf03e7efd258f8ce1c6150':('comma','002C','003C'),
         'b8429ad80ae9c8c316378c48e69d8a72cde8655489201fe77f9e2856088e800a':('period','002E','003E')}

_INCLUSIVE={'percent':'6e1177f73071b14b76a26b57ed275e5ca71589c6feaac72445fc206575cbe94b',
            'R':'f2a908ebf8aefe3d61bdaba88605d03d79536cc6fb49082ce75a5a74c6eb471c'}

# WinAnsi names are misleading in this symbol-only Type 1 repertoire.
_ARITHMETIC = {
    'one': ('1d3c7c645dcf0a516a5d8348f8d68040b307c0691603416bf063bc4691e6826c', 0x31, 0x2B),
    'two': ('3013296ac23f327dfcf7d6141fb9384b79feeeb55a5663995eb665ae6ba2033c', 0x32, 0x2212),
    'three': ('da6a741932b36e8d0e84a85c93f5806fc221f60650f8c39eb357cb622de01716', 0x33, 0xD7),
    'five': ('5e75abda713d7060a48ce00a8031b7ebb873c731549e80b0a1d70e881588f5bd', 0x35, 0x3D),
}


def _arithmetic_cmap(top):
    from fontTools.pens.recordingPen import RecordingPen
    if set(top.charset) != {'.notdef', 'space', *_ARITHMETIC}:
        return None
    pairs = [(0x20, 0x20)]
    for name, (digest, code, value) in _ARITHMETIC.items():
        pen = RecordingPen()
        top.CharStrings[name].draw(pen)
        if hashlib.sha256(repr(pen.value).encode()).hexdigest() != digest:
            return None
        pairs.append((code, value))
    fields = ' '.join(f'<{code:02x}> <{value:04x}>' for code, value in pairs)
    return ('/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CIDSystemInfo '
            '<< /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def /CMapName /VerifiedArithmetic def '
            '/CMapType 2 def 1 begincodespacerange <00> <ff> endcodespacerange '
            f'{len(pairs)} beginbfchar {fields} endbfchar endcmap CMapName currentdict /CMap defineresource pop end end').encode()

# Verified painted outlines, not a mapping for glyph names across fonts.
_GREEK={
    'H9251':('56cefd3cb391e62a6ddde4f2b4e396428bffade1a2bc0a530065b342e74e5ae2','03b1'),
    'H9252':('08bb11473837c7c3b65ed4e9773137c224b2032976295be3e14876b862d240d0','03b2'),
    'H9262':('149b856dacd9c88f8cbbcb8f980a5316a9e26a512667426c663ffc32c1a3e3c1','03bc'),
    'H9254':('ce4b3af0977b9c8db026c06ac4a1ddaffc3b7039d6b717f5c6b9c1454493a509','03b4'),
    'dotlessi':('f0e05a9104d9d636b9111bdf7f1a5dcecc63ae51bf8cecc69cad88dcf0a8a102','03b4'),
    'caron':('a83bba70500e21eeea4cf168ec8abca70f0367d33162c08d86163d49845c08ce','03b2'),
}


# APS 期刊的数学字体把括号、等号、逗号、斜杠画在别的字符位置上：ð 画的是“(”，
# 斜体的“;”画的是逗号。按实际轮廓认定，不按字形名或字体名推断。
_APS_MATH = {
    '6a57c4966188f4b99005c9ac50f8b2e323b5246e60ac26df88165339d2f5a2f3': ('eth', 0x0028),  # (
    '42412fd504944455c49cb6069544ae3c7de998a3f5ecce2c64592660da201a45': ('Thorn', 0x0029),  # )
    '168067ed8012f9282c122d99244415b4c76a55b6275642e0d8a1f17dca7d0a1f': ('onehalf', 0x005B),  # [
    '6244b2d90a2e420c1f89c280561e79bcbbd44d8ea62f834f8fba81f452a08455': ('C138', 0x005D),  # ]
    '27842a07c3942d1a6dea78bb86b631f46bea8891c9176f346ef123f70920e420': ('f', 0x007B),  # {
    '64ddcd79be4985dab2a007f9a965d24c8396b5695be0cf19d6d9b2d7dbfdfd2a': ('g', 0x007D),  # }
    'ec11e2991ddb23c473dce11bde07a4109fae25957170f9e5bf217fbc3dcd3708': ('k', 0x2225),  # ∥
    '12a0dcdcc6b95615a4479200f021cc840b986cee1d7186f669d5b64d9fb3f2ec': ('onequarter', 0x003D),  # =
    '0ca7778c5956a08f5d9fe03e150a6f69e20d714f876dd09ad8b58ed8548aedce': ('thorn', 0x002B),  # +
    '5c24c11c5915d3aa2ee35890f86f6d47fef91e32b1029abd8a2aa489ac1867de': ('zero', 0x2032),  # ′
    'd07b067c8e3cc714b971a6262ffc354a1bcdfa751493cd9667373004403ec871': ('semicolon', 0x002C),  # ,
    'd5eae5f8602ff0630607d9c3f4330718efe7f9b73c24fddbeaa3cd04585efaf6': ('colon', 0x002E),  # .
    'e1aa7c58a9a097d2b52dcdbd7748df8860030c662207b89971190d5824352157': ('equal', 0x002F),  # /
}


def _aps_cmap(doc, x):
    """轮廓核对无误的 APS 数学字体返回完整的 ToUnicode，否则返回 None。"""
    from fontTools.agl import toUnicode
    from fontTools.cffLib import CFFFontSet
    from fontTools.pens.recordingPen import RecordingPen
    (et, enc), (ct, ref) = (doc.xref_get_key(x, key) for key in ('Encoding', 'ToUnicode'))
    first, last = (doc.xref_get_key(x, key) for key in ('FirstChar', 'LastChar'))
    if first[0] != 'int' or last[0] != 'int' or ct not in ('null', 'xref'):
        return None
    names, pairs = {}, {}
    if et == 'xref':
        code = None
        for token in re.findall(r'/[^/\s\[\]]+|\d+', doc.xref_get_key(int(enc.split()[0]), 'Differences')[1]):
            if token.isdigit():
                code = int(token)
            elif code is not None:
                names[code] = token[1:]
                code += 1
    elif (et, enc) == ('name', '/WinAnsiEncoding') and ct == 'null':
        # 原本没有映射的字体不能只补几个字符，要把整套编码写全。
        for code in range(int(first[1]), int(last[1])+1):
            value = bytes([code]).decode('cp1252', 'ignore')
            if value:
                pairs[code] = ord(value)
        names = {58: 'colon', 59: 'semicolon', 61: 'equal'}
    if ct == 'xref':
        cmap = doc.xref_stream(int(ref.split()[0]))
        if not cmap or b'[' in cmap or b'usecmap' in cmap:
            return None
        for section, fields in ((b'bfchar', 2), (b'bfrange', 3)):
            for block in re.findall(b'begin'+section+b'(.*?)end'+section, cmap, re.S):
                values = [int(v, 16) for v in re.findall(rb'<([0-9a-fA-F]+)>', block)]
                for row in zip(*(iter(values),)*fields):
                    low, high, value = (row[0], *row) if fields == 2 else row
                    pairs.update((code, value+code-low) for code in range(low, high+1))
    c = CFFFontSet()
    c.decompile(io.BytesIO(doc.extract_font(x)[-1]), None)
    glyphs, found = c[c.fontNames[0]].CharStrings, False
    for code, name in names.items():
        if name not in glyphs:
            continue
        pen = RecordingPen()
        glyphs[name].draw(pen)
        item = _APS_MATH.get(hashlib.sha256(repr(pen.value).encode()).hexdigest())
        if item and item[0] == name:
            pairs[code], found = item[1], True
        elif ct == 'null' and code not in pairs and len(value := toUnicode(name)) == 1:
            pairs[code] = ord(value)
    if not found or max(pairs) > 255 or max(pairs.values()) > 0xFFFF:
        return None
    items = [f'<{code:02x}> <{value:04x}>' for code, value in sorted(pairs.items())]
    body = ' '.join(f'{len(part)} beginbfchar {" ".join(part)} endbfchar'
                    for part in (items[i:i+100] for i in range(0, len(items), 100)))
    return ('/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CIDSystemInfo '
            '<< /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def /CMapName /VerifiedApsMath def '
            f'/CMapType 2 def 1 begincodespacerange <00> <ff> endcodespacerange {body} '
            'endcmap CMapName currentdict /CMap defineresource pop end end').encode()


def operator_maps(doc):
    """Return private ToUnicode replacements, never edits to shared font streams."""
    from fontTools.cffLib import CFFFontSet
    from fontTools.pens.recordingPen import RecordingPen
    out={}
    for x,ext,kind,base,*_ in {f for page in doc for f in page.get_fonts()}:
        if ext!='cff' or kind!='Type1':continue
        if '+Adv' in base and (data:=_aps_cmap(doc,x)):
            out[x]=data
            continue
        typ,ref=doc.xref_get_key(x,'ToUnicode'); et,enc=doc.xref_get_key(x,'Encoding')
        if et=='xref':
            diff=doc.xref_get_key(int(enc.split()[0]),'Differences')[1]
            if re.search(r'/(?:H9251|dotlessi)\b',diff):
                c=CFFFontSet();c.decompile(io.BytesIO(doc.extract_font(x)[-1]),None);top=c[c.fontNames[0]]
                fields={};code=None
                for tok in re.findall(r'/[\w.]+|\d+',diff):
                    if tok.isdigit():code=int(tok);continue
                    if code is None or code>255:break
                    name=tok[1:]; item=_GREEK.get(name)
                    if item and name in top.CharStrings:
                        pen=RecordingPen();top.CharStrings[name].draw(pen)
                        if hashlib.sha256(repr(pen.value).encode()).hexdigest()==item[0]:fields[code]=(name,item[1])
                    code+=1
                if typ=='xref' and fields:
                    cmap=doc.xref_stream(int(ref.split()[0])); new=cmap
                    for k,(name,value) in fields.items():
                        old={'dotlessi':'0131','caron':'02c7'}.get(name)
                        if old:new=re.sub(rb'(<%02x>\s*)<%s>'%(k,old.encode()),lambda m:m[1]+b'<'+value.encode()+b'>',new,flags=re.I)
                    if new!=cmap:out[x]=new
                elif (typ=='null' and fields and set(top.charset)=={'.notdef',*(n for n,_ in fields.values())}
                      and re.fullmatch(r'\[\s*\d+\s*(?:/H\d+\s*)+\]',diff) and len(fields)==diff.count('/')):
                    pairs=' '.join(f'<{k:02x}> <{v}>' for k,(_,v) in fields.items())
                    out[x]=('/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CIDSystemInfo '
                            '<< /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def /CMapName /VerifiedGreek def '
                            '/CMapType 2 def 1 begincodespacerange <00> <ff> endcodespacerange '
                            f'{len(fields)} beginbfchar {pairs} endbfchar endcmap CMapName currentdict /CMap defineresource pop end end').encode()
                continue
        if typ=='null' and (et,enc)==('name','/WinAnsiEncoding'):
            first, last = (doc.xref_get_key(x, field)[1] for field in ('FirstChar', 'LastChar'))
            if (first, last) == ('49', '53'):
                c=CFFFontSet();c.decompile(io.BytesIO(doc.extract_font(x)[-1]),None)
                if data := _arithmetic_cmap(c[c.fontNames[0]]):
                    out[x] = data
                continue
            # Never invent a partial mapping for a text face. Match the entire
            # two-glyph repertoire, its encoding, and both painted outlines.
            if (first,last)!=('37','82'):continue
            c=CFFFontSet();c.decompile(io.BytesIO(doc.extract_font(x)[-1]),None);top=c[c.fontNames[0]]
            if set(top.charset)!={'.notdef',*_INCLUSIVE}:continue
            for name,digest in _INCLUSIVE.items():
                pen=RecordingPen();top.CharStrings[name].draw(pen)
                if hashlib.sha256(repr(pen.value).encode()).hexdigest()!=digest:break
            else:
                out[x]=(b'/CIDInit /ProcSet findresource begin 12 dict begin begincmap '
                        b'/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def '
                        b'/CMapName /VerifiedOperators def /CMapType 2 def '
                        b'1 begincodespacerange <00> <ff> endcodespacerange '
                        b'2 beginbfchar <25> <2264> <52> <2265> endbfchar '
                        b'endcmap CMapName currentdict /CMap defineresource pop end end')
            continue
        if typ!='xref' or et!='xref':continue
        diff=doc.xref_get_key(int(enc.split()[0]),'Differences')[1]
        if not re.fullmatch(r'\[\s*\d+\s*/comma\s+\d+\s*/period\s*\]',diff):continue
        cmap=doc.xref_stream(int(ref.split()[0])); new=cmap
        c=CFFFontSet();c.decompile(io.BytesIO(doc.extract_font(x)[-1]),None); top=c[c.fontNames[0]]
        for code,name in re.findall(r'(\d+)\s*/(comma|period)',diff):
            if name not in top.CharStrings:continue
            pen=RecordingPen();top.CharStrings[name].draw(pen)
            item=_ANGLES.get(hashlib.sha256(repr(pen.value).encode()).hexdigest())
            if not item or item[0]!=name:continue
            pattern=rb'(<%02x>\s*)<%s>'%(int(code),item[1].encode());new=re.sub(pattern,lambda m:m[1]+b'<'+item[2].encode()+b'>',new,flags=re.I)
        if new!=cmap:out[x]=new
    return out


def apply_operator_maps(doc,maps):
    for font,data in maps.items():
        x=doc.get_new_xref();doc.update_object(x,'<<>>');doc.update_stream(x,data)
        doc.xref_set_key(font,'ToUnicode',f'{x} 0 R')


def repair_delta_copy_maps(doc):
    """Repair a missing copy entry only for the verified Delta1 outline and encoding."""
    from fontTools.cffLib import CFFFontSet
    from fontTools.pens.recordingPen import RecordingPen
    maps = {}
    for x, ext, kind, *_ in {f for page in doc for f in page.get_fonts()}:
        if (ext, kind) != ('cff', 'Type1') or x in maps:
            continue
        et, enc = doc.xref_get_key(x, 'Encoding')
        ct, ref = doc.xref_get_key(x, 'ToUnicode')
        if (et, ct) != ('xref', 'xref'):
            continue
        diff = doc.xref_get_key(int(enc.split()[0]), 'Differences')[1]
        if '/Delta1' not in diff:
            continue
        code = None
        for t in re.findall(r'/[^/\s\[\]]+|\d+', diff):
            if t.isdecimal(): code = int(t)
            elif t == '/Delta1': break
            elif code is not None: code += 1
        else: continue
        if code is None or not 0 <= code < 32: continue
        cmap = doc.xref_stream(int(ref.split()[0]))
        # Do not shadow an existing mapping, including inherited or ranged ones.
        if not cmap or b'usecmap' in cmap or b'[' in cmap: continue
        def pairs(section, fields):
            blocks = re.findall(b'begin'+section+b'(.*?)end'+section,cmap,re.S)
            for block in blocks:
                vals = [int(v,16) for v in re.findall(rb'<([0-9a-fA-F]+)>',block)]
                yield from zip(*(iter(vals),)*fields,strict=True)
        try:
            if not any(lo <= code <= hi for lo,hi in pairs(b'codespacerange',2)): continue
            if any(k == code for k,_ in pairs(b'bfchar',2)): continue
            if any(lo <= code <= hi for lo,hi,_ in pairs(b'bfrange',3)): continue
            c=CFFFontSet(); c.decompile(io.BytesIO(doc.extract_font(x)[-1]),None)
            pen=RecordingPen(); c[c.fontNames[0]].CharStrings['Delta1'].draw(pen)
        except (KeyError, ValueError): continue
        if hashlib.sha256(repr(pen.value).encode()).hexdigest() != 'cf41e7d38da680d1372e212b77f8929b0a17e7333948be0b701ccd4495c034bb': continue
        if cmap.count(b'endcmap')==1:
            maps[x]=cmap.replace(b'endcmap',f'1 beginbfchar\n<{code:02x}> <0394>\nendbfchar\nendcmap'.encode())
    apply_operator_maps(doc,maps)


def restore_columns(target,source,boxes,offset=(0,0)):
    from linguafloat.document_clip import prepare_text_redaction,show_source_region
    from linguafloat.document_core import DocumentError
    areas=[pdf.Rect(b) for b in boxes];dest=[b+(*offset,*offset) for b in areas]
    if not all(source.rect.contains(b) and target.rect.contains(t) for b,t in zip(areas,dest)):
        raise DocumentError('参考文献列超出页面，未恢复。')
    if not prepare_text_redaction(target,strict=True):raise DocumentError('参考文献列无法安全擦除。')
    for t in dest:target.add_redact_annot(t,fill=(1,1,1),cross_out=False)
    target.apply_redactions(images=0,graphics=0,text=0)
    for b,t in zip(areas,dest):
        show_source_region(target,t,source.parent,source.number,clip=b)
        if target.get_textbox(t).split()!=source.get_textbox(b).split():raise DocumentError('参考文献列的复制顺序与原文不同。')
