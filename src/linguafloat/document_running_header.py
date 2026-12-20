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


def recurring_footers(source):
    """Detect verbatim recurring bottom-margin journal imprint footers across >= 3 pages.

    Protects publisher footers (e.g. 'Rev. Mod. Phys., Vol. 87, No. 4, October–December 2015'
    or 'Nature Physics | Volume 21 | May 2025 | 754–759' / 'Nature Physics') from being
    chopped by DocLayout abandon boxes (e.g. '2015' -> '20' + '15') or losing their
    journal masthead hyperlinks.
    """
    found = defaultdict(list)
    for pg in source:
        if pg.rotation or pg.cropbox.x0 or pg.cropbox.y0:
            continue
        height = pg.rect.height
        # Clip to bottom 12% (8% footer band + 4% guard zone above) to avoid full-page dict extraction.
        scan_clip = pdf.Rect(0, height * 0.88, pg.rect.width, height)
        uri_links = [
            (pdf.Rect(l['from']), l.get('uri', ''))
            for l in pg.get_links()
            if l.get('kind') == pdf.LINK_URI and l.get('uri', '').startswith(('http://', 'https://'))
        ]
        all_lines = []
        for b in pg.get_text('dict', clip=scan_clip, flags=pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES)['blocks']:
            if b.get('type') != 0:
                continue
            for line in b.get('lines', []):
                all_lines.append((pdf.Rect(line['bbox']), line))
        for box, line in all_lines:
            if line['dir'] != (1, 0) or box.y0 < height * 0.92 or box.height > 14.5:
                continue
            text = ' '.join(''.join(s['text'] for s in line['spans']).split())
            if len(text) < 6 or re.fullmatch(r'[\d\s\-–—/]+', text):
                continue
            # Never touch a line that sits right against body/footnote text above it.
            padded = (box + (-1.0, -1.0, 1.0, 1.0)) & pg.rect
            if any(
                other is not line and padded.intersects(obox) and obox.y1 < box.y0 + 1.0
                for obox, other in all_lines
            ):
                continue
            has_year = bool(re.search(r'\b(?:18|19|20)\d{2}\b', text)) and len(text) >= 12
            uris = tuple(sorted({uri for lbox, uri in uri_links if padded.intersects(lbox)}))
            if not has_year and not uris:
                continue
            key = (text, round(box.x0 / 2), round(box.y0 / 2), round(box.x1 / 2))
            found[key].append((pg.number, padded, text, has_year, uris))
    result = defaultdict(list)
    for rows in found.values():
        pages = {r[0] for r in rows}
        if len(pages) < 3:
            continue
        has_year = any(r[3] for r in rows)
        uri_sets = [r[4] for r in rows if r[4]]
        has_recurring_uri = len(uri_sets) >= 3 and len(set(uri_sets)) == 1
        if not has_year and not has_recurring_uri:
            continue
        for n, box, text, _, _ in rows:
            result[n].append((box, text))
    return result


def restore_footer_links(source_page, target_page, boxes):
    """Copy verified URI links that lie inside restored recurring footer regions."""
    if not boxes or source_page.rotation or target_page.rotation or source_page.rect != target_page.rect:
        return 0
    existing = list(target_page.get_links())
    added = 0
    for link in source_page.get_links():
        uri = link.get('uri', '')
        if link.get('kind') != pdf.LINK_URI or not uri.startswith(('http://', 'https://')):
            continue
        lbox = pdf.Rect(link['from']) & source_page.rect
        if lbox.is_empty:
            continue
        if not any((b & lbox).get_area() >= lbox.get_area() * 0.45 for b in boxes):
            continue
        if any(e.get('uri') == uri and pdf.Rect(e['from']).intersects(lbox) for e in existing):
            continue
        if any(e.get('uri') != uri and pdf.Rect(e['from']).intersects(lbox) for e in existing):
            continue
        rec = {'kind': pdf.LINK_URI, 'from': lbox, 'uri': uri}
        target_page.insert_link(rec)
        existing.append(rec)
        added += 1
    return added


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
