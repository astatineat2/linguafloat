"""Copy-only repairs for independently inspected one-byte CFF glyph outlines."""
import hashlib
import io
import re


# RecordingPen outline digests, not font names or byte-code assumptions.
GLYPHS = {
    '38c78a4f25190f269020ccd137ce26a9e42267c55eef1ab0d09aeb708db13141':'±',
    'b61d414baa4ad3ac9a372a6293d18b5e516c6f12657617bf99f9e36503e6ab3e':'∼',
    '30a0dbd1d35948f35fd0a03bf89758432f572d1d776d6abcc1dcfd16bf55120f':'≪',
    '63b54339363440a9aed71dbf745e9ebcc79d2b98bef338a41bf7882cd5f63413':'↑',
    '38ba6e8fae30655bab0338ccdf5eda8a6e84735997bdbb2fa99176011622ffa9':'↓',
    '40fd13ddc62f5500822cdaecf37a04f918d12300a6f2bda03759aee6a60fcd8b':'∝',
    '1e6bc58a67c93b8af5f8ba53e81515bfc312c83096c627916af53f5ef7977b37':'(',
    'a024d79f0a0289bdbd4f319edb2b42549b566d2c9380ab7180e13772632872db':')',
    '1d3c7c645dcf0a516a5d8348f8d68040b307c0691603416bf063bc4691e6826c':'+',
    '0b58efc1c102374d6aba71033844392fdebc3f297f94b88035c29abc0298edef':'=',
    '3013296ac23f327dfcf7d6141fb9384b79feeeb55a5663995eb665ae6ba2033c':'−',
    '0c94267b920b2f5c5527c1e5dbd869e74bb8f73755ac592ff78c5a4e4d69e5e0':'μ',
    'a1e818621104fbf1fd0ee953c4050e5e7887b1974e5902092ab17922b19cca16':'π',
    '6cd5e62b036c21dd9856e6901b39a77f197e277d2da56155428af19139ca37f3':'ϕ',
    '850d7d8982bd3b947c477b49124ca0305c52532fcdbd1c647de4be88fc0ece48':'ω',
    '401c507f273225fb9ba5657d5a7dc135c06ac988d8b43aa4d326b3cdace225c4':'.',
    '607e5b5ae1b7984c45ebd8cb7fa1c1de90b725de97d412b327f9b04c9f71d13e':',',
    'b9b30bf70d7ebc7f4f133cfd994d640ff009756eff26b937e47c36f1190e0cc8':'/',
    '51de86eed939174e86ee444813448e05a83ca15e734d682998dcf56a4868cfbe':'Δ',
}


def corrected_cmap(data, verified):
    if b'usecmap' in data or data.count(b'begincodespacerange')!=1: return None
    space=re.search(rb'1\s+begincodespacerange\s*<([\da-fA-F]{2})>\s*<([\da-fA-F]{2})>\s*endcodespacerange',data)
    if not space: return None
    entries={}; blocks=list(re.finditer(rb'(\d+)\s+beginbf(char|range)\s+(.*?)endbf\2',data,re.S))
    if len(blocks)!=data.count(b'beginbf') or b'begincid' in data or data.count(b'endcmap')!=1:return None
    for m in blocks:
        pair=rb'<([\da-fA-F]{2})>\s*'; dest=rb'<([\da-fA-F]{4})>\s*'
        pattern=pair+(pair if m[2]==b'range' else b'')+dest
        if re.sub(pattern,b'',m[3]).strip():return None
        rows=re.findall(pattern,m[3]);
        if len(rows)!=int(m[1]):return None
        for row in rows:
            nums=[int(x,16) for x in row]; start=nums[0]; end=nums[-2]; value=nums[-1]
            if end<start or value+end-start>0xffff:return None
            for k in range(start,end+1):
                if k in entries:return None
                entries[k]=value+k-start
    additions={k:ord(c) for k,c in verified.items() if entries.get(k) in (None,k,0xfffd) and entries.get(k)!=ord(c)}
    if not additions:return None
    entries.update(additions);lo=min(int(space[1],16),min(entries));hi=max(int(space[2],16),max(entries))
    data=data[:space.start()]+f'1 begincodespacerange <{lo:02x}> <{hi:02x}> endcodespacerange'.encode()+data[space.end():]
    data=re.sub(rb'\d+\s+beginbf(char|range)\s+.*?endbf\1',b'',data,flags=re.S)
    items=sorted(entries.items()); lines=[]
    for i in range(0,len(items),100):
        part=items[i:i+100]; lines.append(f'{len(part)} beginbfchar\n'+''.join(f'<{k:02x}> <{v:04x}>\n' for k,v in part)+'endbfchar\n')
    return data.replace(b'endcmap', ''.join(lines).encode()+b'endcmap',1)


def repair_outline_copy(doc):
    from fontTools.cffLib import CFFFontSet
    from fontTools.pens.recordingPen import RecordingPen
    from linguafloat.document_source_fidelity import apply_operator_maps
    replacements={}
    for x,ext,kind in {(r[0],r[1],r[2]) for p in doc for r in p.get_fonts()}:
        if (ext,kind)!=('cff','Type1'):continue
        et,enc=doc.xref_get_key(x,'Encoding'); ct,ref=doc.xref_get_key(x,'ToUnicode')
        if et!='xref' or ct!='xref':continue
        diff=doc.xref_get_key(int(enc.split()[0]),'Differences')[1]
        if not re.search(r'/\.\d{4}\b',diff):continue
        try:
            font=CFFFontSet();font.decompile(io.BytesIO(doc.extract_font(x)[-1]),None); glyphs=font[font.fontNames[0]].CharStrings
            code=None;verified={}
            for tok in re.findall(r'/[^/\s\[\]]+|\d+',diff):
                if tok.isdigit(): code=int(tok);continue
                if code is None or code>255:break
                if tok[1:] in glyphs:
                    pen=RecordingPen();glyphs[tok[1:]].draw(pen); value=GLYPHS.get(hashlib.sha256(repr(pen.value).encode()).hexdigest())
                    if value:verified[code]=value
                code+=1
            if verified and (new:=corrected_cmap(doc.xref_stream(int(ref.split()[0])),verified)):replacements[x]=new
        except (ValueError,KeyError,IndexError,AssertionError):continue
    apply_operator_maps(doc,replacements)
