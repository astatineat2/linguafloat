"""Conservative repairs of freshly generated, unpublished native PDF panels."""
from collections import Counter
import json
from pathlib import Path
import re
import tempfile

from linguafloat.document_core import Cancelled
from linguafloat.document_quantities import assess
from linguafloat.document_review import FIGURE_CAPTION, HAN, copy_key, normalized


def capture_accepted(translator, docs):
    """Ephemeral witnesses only: never treat engine text as proof of what was printed."""
    from linguafloat.document_layout import bounds
    rows = {}
    for page in docs.page:
        for p in page.pdf_paragraph:
            runs = [part.pdf_same_style_unicode_characters for part in p.pdf_paragraph_composition]
            if not p.box or not runs or not all(runs) or not p.pdf_style:
                continue
            if any(run.pdf_style != p.pdf_style for run in runs):
                continue
            text = ''.join(run.unicode or '' for run in runs)
            if HAN.search(text) and (box := bounds(p.box)):
                rows.setdefault(page.page_number,[]).append((box,text,p.layout_label))
    translator._review_accepted = rows


def _native_spans(page, box):
    import pymupdf as pdf
    return [s for b in page.get_text('dict', flags=pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES)['blocks']
            for line in b.get('lines',[]) for s in line['spans'] if pdf.Rect(s['bbox']).intersects(box) and s['text'].strip()]


def _panel_edit(input_path, out, index, area, original, replacement, size, resolver, *, caption=False, caption_text=None):
    import pymupdf as pdf
    from linguafloat.document_layout_review import ink_conflicts
    rect = pdf.Rect(area)
    with pdf.open(input_path) as doc:
        page = doc[index]
        if page.rotation or not page.rect.contains(rect) or rect.is_empty:
            return None
        old = _native_spans(page, rect)
        if any(not rect.contains(pdf.Rect(s['bbox'])) for s in old):
            return None
        if not caption and normalized(''.join(s['text'] for s in old)) != normalized(original):
            return None
        if caption and Counter(normalized(''.join(s['text'] for s in old))) != Counter(normalized(caption_text or replacement)):
            return None
        if any(s['flags'] & 19 or s['color'] & 0xFFFFFF for s in old):  # opaque black can also be signed ARGB
            return None
        if any(rect.intersects(link['from']) for link in page.get_links()) or any(rect.intersects(a.rect) for a in page.annots() or ()):
            return None
        if any(rect.intersects(pdf.Rect(i['bbox'])) for i in page.get_image_info()):
            return None
        if any(rect.intersects(d['rect']+(-.25,-.25,.25,.25)) for d in page.get_drawings()):
            return None
        # Rewrap at the original size. Do not shrink a single troublesome cell or glyph.
        lines, line, width = [], '', 0.
        for word in re.findall(r'[A-Za-z0-9_./%+−-]+|.',replacement.replace('\n',' ')):
            length = sum(f.text_length(s,fontsize=size) for s,f in resolver.runs(word))
            if length > rect.width-2:
                return None
            if width+length > rect.width-2 and line:
                lines.append(line.rstrip()); line, width = '',0.
            line += word; width += length
        if line.strip(): lines.append(line.rstrip())
        if not lines or (len(lines)-1)*size*1.35+size*1.25 > rect.height:
            return None
        # Snapshot neighboring pixels and all text outside the edit. Nested XObjects can be shared.
        def witnesses(pg):
            pix = pg.get_pixmap(alpha=False)
            pix.set_rect((rect + (-2,-2,2,2)).irect,(255,255,255))
            texts = [s['text'] for s in _native_spans(pg,pg.rect) if not rect.intersects(pdf.Rect(s['bbox']))]
            links = [{k:v for k,v in l.items() if k not in {'xref','id'}} for l in pg.get_links()]
            return pix.digest, texts, links
        before = witnesses(page)
        if old:
            page.add_redact_annot(rect,fill=False,cross_out=False)
            page.apply_redactions(images=0,graphics=0,text=0)
        for i,text in enumerate(lines):
            resolver.draw_line(page,(rect.x0+1,rect.y0+size*(1+i*1.35)),text,fontsize=size)
        doc.save(out,garbage=3,deflate=True)
    with pdf.open(out) as check, pdf.open(input_path) as previous:
        page=check[index]
        written = page.get_textbox(rect)
        if (normalized(written)!=normalized(replacement) or witnesses(page)!=before or any(ink_conflicts(page,rect)[:2])):
            return None
        for j,other in enumerate(previous):
            if j!=index and (other.get_pixmap().digest!=check[j].get_pixmap().digest or
                             other.get_text()!=check[j].get_text() or other.rect!=check[j].rect):
                return None
        return written


def _continued(job, source, number, rect, files, text, old, size, resolver, caption, temp):
    """Add a real continuation only when all output variants can be kept in sync."""
    import pymupdf as pdf
    from linguafloat.document_pdf import append_bilingual
    marker = '译文见续页'
    prepared=[]
    page_rect=source[number].rect
    if job.bilingual_layout!='side_by_side' or page_rect.width<180 or page_rect.height<180:
        return []
    supplemental=Path(temp)/'supplement.pdf'
    blank=Path(temp)/'blank.pdf'
    with pdf.open() as d:
        d.new_page(width=page_rect.width,height=page_rect.height); d.save(blank)
    if not _panel_edit(blank,supplemental,0,page_rect+(36,48,-36,-48),'',text,max(size,10),resolver): return []
    with pdf.open(supplemental) as translated:
        for i,(path,index,shift) in enumerate(files):
            mark=Path(temp)/f'mark-{i}.pdf'; out=Path(temp)/f'continued-{i}.pdf'
            if not _panel_edit(path,mark,index,rect+shift,old,marker,size,resolver,caption=caption,caption_text=text): return []
            with pdf.open(mark) as document:
                if i==0:
                    first='Original %d | Translation 1/1' % (number+1)
                    def header(sheet, new):
                        hits=sheet.search_for(first,clip=pdf.Rect(0,0,sheet.rect.width,25))
                        if len(hits)!=1:return False
                        sheet.add_redact_annot(hits[0],fill=False,cross_out=False)
                        sheet.apply_redactions(images=0,graphics=0,text=0)
                        sheet.insert_text((12,17),new,fontsize=9)
                        return True
                    if not header(document[index],first.replace('1/1','1/2')):return []
                    with pdf.open() as extra:
                        append_bilingual(extra,source,number,translated,'side_by_side')
                        if not header(extra[0],first.replace('1/1','2/2')):return []
                        document.insert_pdf(extra,start_at=index+1)
                else:
                    document.insert_pdf(translated,start_at=index+1)
                document.save(out,garbage=3,deflate=True)
            with pdf.open(out) as checked, pdf.open(mark) as prior:
                if len(checked)!=len(prior)+1:return []
                for j,page in enumerate(prior):
                    now=checked[j+(j>index)]
                    if j!=index and (now.get_pixmap().digest!=page.get_pixmap().digest or now.get_text()!=page.get_text()):return []
                    # Page insertion can adjust jump indices. Refuse a candidate that breaks an existing link.
                    def links(pg, remap):
                        return [(r['kind'],tuple(r['from']),r.get('uri'),r.get('page',-1)+(remap and r.get('page',-1)>index)) for r in pg.get_links()]
                    if links(page,True)!=links(now,False):return []
                clip=page_rect+shift
                written=checked[index+1].get_textbox(clip)
                if normalized(written)!=normalized(text) or normalized(marker) not in normalized(checked[index].get_textbox(rect+shift)):return []
                prepared.append((out,path,written))
    return prepared


def _reading_panel(path, dest, index, clip, area, target, replacement, page_number):
    """Rebuild native reading paragraphs together, in their existing copy order."""
    import pymupdf as pdf
    from linguafloat.document_pdf import render_text_pdf

    fragment = dest.with_suffix('.fragment.pdf')
    def outside(page):
        pix = page.get_pixmap(alpha=False)
        pix.set_rect((area + (-1,-1,1,1)).irect, (255,255,255))
        return pix.digest
    def copied(page):
        return [b[4].strip() for b in page.get_text('blocks') if b[6]==0]
    with pdf.open(path) as doc:
        page = doc[index]
        if (page.rotation or not page.rect.contains(clip) or any(clip.intersects(l['from']) for l in page.get_links())
                or any(clip.intersects(a.rect) for a in page.annots() or ())
                or any(clip.intersects(pdf.Rect(i['bbox'])) for i in page.get_image_info())
                or any(clip.intersects(d['rect']+(-.1,-.1,.1,.1)) for d in page.get_drawings())):
            return None
        paragraphs = [b[4].strip() for b in page.get_text('blocks',clip=clip) if b[6]==0]
        if not paragraphs or paragraphs[0] != f'Page {page_number}': return None
        hits = [i for i,t in enumerate(paragraphs) if copy_key(t)==copy_key(target)]
        if len(hits)!=1 or not hits[0]: return None
        before = outside(page)
        expected = copied(page)
        # The source panel can contain identical words. Only change this panel's block.
        blocks = [b for b in page.get_text('blocks') if b[6]==0]
        selected = [i for i,b in enumerate(blocks) if clip.contains(pdf.Rect(b[:4])) and copy_key(b[4])==copy_key(target)]
        if len(selected)!=1: return None
        expected[selected[0]] = replacement
        paragraphs[hits[0]] = replacement
        def unwrap(text):
            return re.sub(r'(?<=[\x21-\x7e])\n(?=[\x21-\x7e])',' ',text).replace('\n','')
        render_text_pdf('\n'.join(map(unwrap,paragraphs[1:])), fragment, page_number)
        with pdf.open(fragment) as body:
            if len(body)!=1 or abs(clip.width-body[0].rect.width)>1 or clip.height+1<body[0].rect.height: return None
            page.add_redact_annot(clip,fill=False,cross_out=False)
            page.apply_redactions(images=0,graphics=0,text=0)
            page.show_pdf_page(body[0].rect+(clip.x0,clip.y0,clip.x0,clip.y0),body,0)
        doc.save(dest,garbage=3,deflate=True)
    with pdf.open(dest) as check, pdf.open(path) as old:
        def exact(text): return ''.join(text.split())
        page=check[index]
        if list(map(exact,copied(page)))!=list(map(exact,expected)) or outside(page)!=before: return None
        if any(not s.get('alpha',255) for s in _native_spans(page,area)): return None
        def links(page): return [{k:v for k,v in link.items() if k!='xref'} for link in page.get_links()]
        for n,p in enumerate(old):
            if links(p)!=links(check[n]): return None
            if n!=index and (p.get_pixmap().digest!=check[n].get_pixmap().digest or p.get_text()!=check[n].get_text()): return None
        written=page.get_textbox(area)
        return written if exact(written)==exact(replacement) else None


def repair_reading(job,work,outputs,translator,mapping,sheets,proposals,online):
    """Reflowed coordinates are not source coordinates. Require a unique whole native target block."""
    import pymupdf as pdf
    from linguafloat.document_preflight import _ask,review_batch
    from linguafloat.document_references import reference_boxes
    from linguafloat.document_scientific import missing_body_translation,missing_plural_identifiers,lost_elevated_comparison
    if not online: return []
    dual=next(Path(p) for p in outputs if Path(p).name.endswith('.双语.pdf'))
    mono=next((Path(p) for p in outputs if Path(p)!=dual),work/'export-panel.pdf')
    if not mono.is_file(): return []
    repaired=[]; by_page={r['source']:r for r in mapping}
    for row,text in proposals:
        translator.control.checkpoint()
        n=row['source_page']-1; src=row['source']; target=row.get('whole_target','') if row.get('context_only') else row['target']
        if n not in by_page or by_page[n]['count']!=1: continue
        with pdf.open(job.source) as original:
            if sum(copy_key(b[4])==copy_key(src) for b in original[n].get_text('blocks') if b[6]==0)!=1: continue
        if (not target or not HAN.search(text) or any(assess(src,text)) or missing_body_translation(src,text,job.target)
                or missing_plural_identifiers(src,text) or lost_elevated_comparison(src,text) or
                re.search(r'[{}<>]|\b(?:inline-eq|disp-formula)-',src+text) or reference_boxes(job.reference_boundary,n)):
            continue
        matches=[]
        with pdf.open(dual) as doc:
            for index,(_,_,_,clip) in enumerate(sheets.get(n,())):
                out=sheets[n][index][0]-1; page=doc[out]
                for block in page.get_text('blocks',clip=clip):
                    if block[6]==0 and copy_key(block[4])==copy_key(target):
                        matches.append((out,by_page[n]['start']+index,clip,pdf.Rect(block[:4])))
            if len(matches)!=1: continue
            out,idx,clip,box=matches[0]
            spans=_native_spans(doc[out],box)
            if not spans or any(s['font'] not in ('NimbusSans-Regular','Droid Sans Fallback Regular') or abs(s['size']-11)>.1 for s in spans):continue
            area=pdf.Rect(box.x0-1,box.y0-1,clip.x1-42,box.y1+2)
        try:
            if review_batch([{'source':src,'target':text}],lambda m:_ask(translator,m))[0]['status']!='ok': continue
        except Cancelled: raise
        except Exception: continue
        with tempfile.TemporaryDirectory(dir=work) as temp:
            with pdf.open(mono) as original:
                mono_clip = original[idx].rect
            files=[(dual,out,clip,area),(mono,idx,mono_clip,area-(clip.x0,clip.y0,clip.x0,clip.y0))]; staged=[]
            for i,(path,index,panel,rect) in enumerate(files):
                dest=Path(temp)/f'{i}.pdf'
                try: written=_reading_panel(path,dest,index,panel,rect,target,text,n+1)
                except (ValueError,RuntimeError): break
                if not written: break
                staged.append((dest,path,written))
            if len(staged)!=2: continue
            for dest,path,_ in staged: dest.replace(path)
            repaired.append(dict(kind='semantic',source_page=n+1,pdf_page=out+1,before=target,
                updated_pair=dict(source_page=n+1,source=src,target=staged[0][2])))
    return repaired


def repair_candidates(job, work, outputs, translator, mapping, sheets, layout, local, proposals, online):
    import pymupdf as pdf
    from linguafloat.document_fonts import FitzFontResolver
    from linguafloat.document_postprocess import FOLDER, digest
    from linguafloat.document_preflight import _ask, review_batch
    from linguafloat.document_references import reference_boxes, reference_page_only
    from linguafloat.document_scientific import lost_elevated_comparison, missing_body_translation, missing_plural_identifiers
    if job.pdf_mode=='reading':
        return repair_reading(job,work,outputs,translator,mapping,sheets,proposals,online)
    if not job.chinese_font or not job.latin_font:
        for item,_ in proposals: item['repair_reason']='未配置可用于重新排版的中西文字体'
        return []
    dual = next(Path(p) for p in outputs if Path(p).name.endswith('.双语.pdf'))
    bodies = [Path(p) for p in outputs if Path(p)!=dual]
    artifact = work / FOLDER / 'body.pdf'
    if artifact.is_file(): bodies.append(artifact)
    by_page = {r['source']:r for r in mapping}
    accepted = getattr(translator,'_review_accepted',{})
    repairs = []
    used = set()
    resolver = None
    with pdf.open(job.source) as src:
        for item, suggested in [*proposals,*[(r,None) for r in local['issues'] if r['kind'] in {'retained','missing','undrawn','layout-overlap'}]]:
            translator.control.checkpoint()
            n = item['source_page']-1
            item['repair_reason']='原页与成品不是一对一的可编辑页面，或属于保护区'
            if n not in by_page or by_page[n]['count']!=1 or len(sheets.get(n,()))!=1 or reference_page_only(job.reference_boundary,n): continue
            output,_,_,clip=sheets[n][0]
            page = src[n]
            if page.rotation or abs(clip.width-page.rect.width)>1 or abs(clip.height-page.rect.height)>1: continue
            offset=(clip.x0,clip.y0,clip.x0,clip.y0)
            caption=item['kind']=='layout-overlap'
            box=pdf.Rect(item['box'])
            if caption: box=box-offset
            blocks=[b for b in page.get_text('blocks') if b[6]==0 and (pdf.Rect(b[:4]) & box).get_area()>.6*box.get_area()]
            item['repair_reason']=f'有 {len(blocks)} 个原生文字块覆盖所选区域，不能唯一定位'
            if len(blocks)!=1: continue
            native=blocks[0]; frame=pdf.Rect(native[:4]); source=native[4].strip()
            item['repair_reason']='定位到的原文块与送审原文不完全一致，或不是独立图注'
            if not caption and normalized(source)!=normalized(item['source']): continue
            if caption and (not FIGURE_CAPTION.match(source) or len(re.findall(r'(?im)^\s*(?:Fig(?:ure)?\.?|Table)\s+\d+',source))!=1): continue
            item['repair_reason']='该块与受保护的文献、链接或图表相交，不能整块替换'
            if any(frame.intersects(pdf.Rect(b)) for b in reference_boxes(job.reference_boundary,n)): continue
            if any(frame.intersects(pdf.Rect(link['from'])) for link in page.get_links()): continue
            regions=layout.get('normal_preserved_regions',{}).get(str(n),[])
            if any(frame.intersects(pdf.Rect(r['box'])*page.transformation_matrix) for r in regions): continue
            spans=_native_spans(page,frame)
            item['repair_reason']='原文块含不同字号、特殊字形或不可安全替换的字体，整段覆盖会破坏版式'
            if not spans or any(s['flags'] & 19 for s in spans) or max(s['size'] for s in spans)-min(s['size'] for s in spans)>1: continue
            size=spans[0]['size']
            if not 6<=size<=20: continue
            witness=[]
            for b,t,role in accepted.get(n,[]):
                r=pdf.Rect(b)*page.transformation_matrix
                if r.get_area() and (r & frame).get_area()>.85*r.get_area(): witness.append((r,t,role))
            if caption:
                item['repair_reason']='排版底稿不能唯一确定同一条图注及其已接受的译文'
                if not witness or any(r[2] not in {'figure_caption','table_caption'} for r in witness): continue
                if len({r[2] for r in witness})!=1: continue
                text=''.join(r[1] for r in witness)
                if not re.match(r'^\s*[图表]\s*\d+',text) or len(re.findall(r'[图表]\s*\d+',text))!=1: continue
            else:
                text=suggested or (witness[0][1] if len(witness)==1 and (witness[0][0]&frame).get_area()>.75*frame.get_area() else '')
            item['repair_reason']='没有可核实的局部译文，或成品与待替换文字不符'
            if not text and (not online or item['kind'] not in {'retained','missing'}): continue
            if item['kind']=='undrawn' and not text: continue
            old = '' if item['kind'] in {'missing','undrawn'} else item.get('target','')
            area=pdf.Rect(item.get('target_box',frame))+(-1,-1,1,1)
            key=(n,tuple(frame))
            if key in used: continue
            if not text:
                # Only spend a translation request after establishing a native, replaceable text box.
                with pdf.open(dual) as check:
                    if normalized(check[output-1].get_textbox(area+offset))!=normalized(old): continue
                    if item['kind']=='missing' and HAN.search(check[output-1].get_textbox(clip)):
                        # Absence at the source coordinates is not proof the translation is absent elsewhere.
                        continue
                try:
                    text=translator.translate_fragment(source,'',part='译后校对局部补译')
                except Cancelled: raise
                except Exception: continue
            item['repair_reason']='候选未通过文字、数值、科学标识或格式校验'
            if not isinstance(text,str) or not HAN.search(text) or any(assess(source,text)) or any(c in text for c in '{}<>'):
                continue
            if (missing_body_translation(source,text,job.target) or missing_plural_identifiers(source,text)
                    or lost_elevated_comparison(source,text) or re.search(r'\b(?:inline-eq|disp-formula)-[\w-]+',source,re.I)):
                continue
            if suggested or (not witness and not caption):
                item['repair_reason']='局部候选与原文的独立语义复核未通过'
                try:
                    if not online or review_batch([dict(source=source,target=text)],lambda m:_ask(translator,m))[0]['status']!='ok': continue
                except Cancelled: raise
                except Exception: continue
            item['repair_reason']='尝试原位排版及可用续页方案，未取得同时满足文字回读、邻区和链接检查的输出'
            used.add(key)
            files=[(dual,output-1,offset),*((path,by_page[n]['start'],(0,0,0,0)) for path in bodies)]
            # Only expand downward within this column and never past the next source block.
            bottom=min([page.rect.y1-4,*[b[1]-2 for b in page.get_text('blocks') if b[1]>=area.y1
                                       and b[0]<area.x1 and b[2]>area.x0]])
            bottom=min(bottom,area.y1+size*4)
            attempts=[area]
            if bottom>area.y1+size:
                attempts.append(pdf.Rect(area.x0,area.y0,area.x1,bottom))
            with tempfile.TemporaryDirectory(dir=work) as temp:
                for attempt,available in enumerate(attempts):
                    candidates=[]
                    for i,(path,index,shift) in enumerate(files):
                        result=Path(temp)/f'{attempt}-{i}.pdf'
                        try:
                            resolver=resolver or FitzFontResolver(job.chinese_font,job.latin_font)
                            written=_panel_edit(path,result,index,available+shift,old,text,size,resolver,caption=caption)
                        except (ValueError,RuntimeError): break
                        if not written: break
                        candidates.append((result,path,written))
                    if len(candidates)==len(files): break
                continued=False
                if len(candidates)!=len(files):
                    # The new original panel would need all internal jumps rebuilt. For those papers keep the safer original.
                    if not any(link['kind'] in (pdf.LINK_GOTO,pdf.LINK_NAMED) for link in page.get_links()):
                        try:
                            candidates=_continued(job,src,n,area,files,text,old,size,resolver,caption,temp)
                        except (ValueError,RuntimeError): candidates=[]
                        continued=bool(candidates)
                if len(candidates)!=len(files): continue
                item.pop('repair_reason',None)
                for result,path,_ in candidates: result.replace(path)
                row=dict(source_page=n+1,pdf_page=output,kind=item['kind'],before=old,
                         source=source,after=candidates[0][2],verification='readback')
                if continued:
                    by_page[n]['count']+=1
                    for later in mapping:
                        if later['start']>by_page[n]['start']: later['start']+=1
                    row['continuation']=output+1
                if suggested or item['kind'] in {'retained','missing'}:
                    row['updated_pair']=dict(source_page=n+1,source=source,target=candidates[0][2])
                repairs.append(row)
                if continued: break  # Original finding page numbers must not be reused after insertion.
    if repairs and artifact.exists():
        manifest_path=artifact.with_name('manifest.json')
        manifest=json.loads(manifest_path.read_bytes()); manifest['body_sha256']=digest(artifact); manifest['pages']=mapping
        manifest_path.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),'utf8')
    if any('continuation' in r for r in repairs) and (work/'export-pages.json').exists():
        (work/'export-pages.json').write_text(json.dumps(mapping),'utf8')
    return repairs
