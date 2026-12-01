"""Restore only recurring publication metadata missing from an otherwise blank header."""
import re
from collections import defaultdict
import pymupdf as pdf


def recurring_headers(source):
    found=defaultdict(list)
    for pg in source:
        if pg.rotation: continue
        band=pdf.Rect(0,0,pg.rect.width,pg.rect.height*.1)
        for b in pg.get_text('dict',clip=band,flags=0)['blocks']:
            for line in b.get('lines',[]):
                text=''.join(s['text'] for s in line['spans']).strip()
                if line['dir']!=(1,0) or not re.search(r'\b(?:19|20)\d{2}\b',text) or not re.search(r'\b\d+\s*:\s*\d+\b',text):continue
                box=pdf.Rect(line['bbox']);key=(' '.join(text.split()),round(box.x0),round(box.y0),round(box.x1))
                found[key].append((pg.number,box,text))
    result=defaultdict(list)
    for rows in found.values():
        if len({r[0] for r in rows})>=3:
            for n,box,text in rows: result[n].append((box,text))
    return result


def restore_headers(source,n,target,rows):
    from linguafloat.document_clip import show_source_region
    if source[n].rect!=target.rect or target.rotation: return 0
    restored=0
    for box,text in rows:
        area=(box+(-1,-1,1,1))&target.rect
        if target.get_textbox(area).strip() or any(area.intersects(l['from']) for l in source[n].get_links()):continue
        pix=target.get_pixmap(clip=area,colorspace=pdf.csGRAY,alpha=False)
        if min(pix.samples,default=0)!=255:continue
        show_source_region(target,area,source,n)
        restored+=1
    return restored


def verify_header(source, target, panel, box, text, recurring):
    if source.rotation or target.rotation or abs(source.rect.width-panel.width)>.2 or abs(source.rect.height-panel.height)>.2:
        return False
    if box.is_empty or box.y0 < 0 or box.y1 > source.rect.height*.1:
        return False
    anchors = [(b,t) for b,t in recurring if ((b & box).get_area() >= b.get_area()*.9)]
    if len(anchors) != 1:
        return False
    journal = ' '.join(anchors[0][1].split())
    src_lines = [' '.join(s.split()) for s in text.splitlines() if s.strip()]
    dx, dy = panel.x0, panel.y0
    area = (box + (-3, -3, 3, 3) + (dx,dy,dx,dy)) & panel
    actual = [' '.join(line.split()) for line in target.get_textbox(area).splitlines() if line.strip()]
    if len(src_lines)==len(actual)==3 and src_lines.count(journal)==1:
        return _verify_masthead(source,target,box,area,journal,src_lines,actual)
    numbers = [re.fullmatch(r'Page\s+(\d+)\s+of\s+(\d+)', line) for line in src_lines if line != journal]
    if len(src_lines) != 2 or src_lines.count(journal) != 1 or len(numbers) != 1 or not numbers[0]:
        return False
    page, total = numbers[0].groups()
    if not 1 <= int(page) <= int(total):
        return False
    return (len(actual) == 2 and actual.count(journal) == 1 and any(
        re.fullmatch(rf'第\s*{page}\s*页\s*[，,]\s*共\s*{total}\s*页', line) for line in actual))


def _verify_masthead(source,target,box,area,journal,original,actual):
    doi=[line for line in original if re.fullmatch(r'https://doi\.org/10\.\d{4,9}/[^\s]+',line)]
    if len(doi)!=1 or actual.count(doi[0])!=1:
        return False
    headline=next(line for line in original if line not in (journal,doi[0]))
    match=re.fullmatch(r'(\S+) et al\. '+re.escape(headline)+r' (\(\d{4}\) \d+:\d+)',journal)
    if not match:
        return False
    imprint=[line for line in actual if line.endswith(match[2])]
    if len(imprint)!=1:
        return False
    displayed=next(line for line in actual if line not in (imprint[0],doi[0]))
    if not re.fullmatch(re.escape(match[1])+r'\s+等[，,]\s*'+re.escape(displayed)+r'\s+'+re.escape(match[2]),imprint[0]) and not (displayed==headline and imprint[0]==journal):
        return False
    for pg,region in ((source,box+(-1,-1,1,1)),(target,area)):
        if not any(l.get('uri')==doi[0] and region.contains(l['from']) for l in pg.get_links()):
            return False
    return True


def preserve_tagged_hyphens(source,copied):
    """Page import omits StructTreeRoot. Lift only its provable U+00AD mappings into the local streams."""
    doc=source.parent; dst=copied.parent
    text=source.get_text(); old=copied.get_text()
    if '\xad' not in text or old==text or old.replace('\xad','-')!=text.replace('\xad','-'):return False
    if doc.xref_get_key(doc.pdf_catalog(),'StructTreeRoot')[0]!='xref':return False
    owner=('xref',f'{source.xref} 0 R'); ids=set()
    for i in range(1,doc.xref_length()):
        if doc.xref_get_key(i,'ActualText')!=('string','\xad') or doc.xref_get_key(i,'Pg')!=owner:continue
        typ,val=doc.xref_get_key(i,'K')
        if typ=='int': ids.add(int(val))
    if not ids:return False
    edits={};seen=[]
    # Only a simple marked-content property dictionary. Leave arbitrary streams,
    # inline images, nested dictionaries and existing ActualText entries alone.
    pattern=rb'(/[A-Za-z]+\s*<<\s*(?:/Lang\s*\([a-zA-Z-]+\)\s*)?/MCID\s+(\d+)\s*)(>>\s*BDC\b)'
    def lift(m):
        if int(m[2]) not in ids:return m[0]
        seen.append(int(m[2]));return m[1]+b'/ActualText <FEFF00AD>'+m[3]
    for x in copied.get_contents():
        data=dst.xref_stream(x)
        if re.search(rb'\bBI\b',data):return False
        updated=re.sub(pattern,lift,data)
        if data!=updated:edits[x]=(data,updated)
    if sorted(seen)!=sorted(ids):return False
    before=copied.get_pixmap(alpha=False).digest
    for x,(_,updated) in edits.items():dst.update_stream(x,updated)
    if copied.get_text()==text and copied.get_pixmap(alpha=False).digest==before:return True
    for x,(data,_) in edits.items():dst.update_stream(x,data)
    return False
