"""Restore external actions only when their visible target can be established."""
import re
import pymupdf as pdf


def restore(source, target, offset=(0,0)):
    if source.rotation or target.rotation or source.cropbox.x0 or source.cropbox.y0:return 0
    dx,dy=offset;panel=source.rect+(dx,dy,dx,dy);existing=target.get_links()
    added=0
    for link in source.get_links():
        uri=link.get('uri','');box=pdf.Rect(link['from']) & source.rect
        if not re.match(r'^(?:https?://\S+|mailto:[^\s@]+@\S+)$',uri,re.I) or box.is_empty:continue
        region=box+(dx,dy,dx,dy);src=' '.join(source.get_textbox(box).split())
        # Identical native artwork or text at the same position: do not attach
        # links to unrelated translated text merely because a box overlaps it.
        if src and src==' '.join(target.get_textbox(region).split()):
            a=source.get_pixmap(matrix=pdf.Matrix(2,2).pretranslate(dx,dy),clip=box);b=target.get_pixmap(matrix=pdf.Matrix(2,2),clip=region)
            same=(a.width,a.height,a.samples)==(b.width,b.height,b.samples)
        elif not src:
            a=source.get_pixmap(matrix=pdf.Matrix(2,2).pretranslate(dx,dy),clip=box,colorspace=pdf.csGRAY,alpha=False)
            b=target.get_pixmap(matrix=pdf.Matrix(2,2),clip=region,colorspace=pdf.csGRAY,alpha=False)
            same=bool(a.samples) and min(a.samples)<250 and (a.width,a.height,a.samples)==(b.width,b.height,b.samples)
        else:same=False
        if not same:
            # First try exact literal URL / DOI / email / Elsevier refhub search so
            # relocated bottom-margin footnote URLs or emails bind to their true new
            # coordinates rather than falling back to stale source positions.
            term=re.sub(r'^(?:https?://|mailto:)','',uri,flags=re.I)
            found=[]
            if len(term)>=6 and (uri.lower().startswith('mailto:') or '.' in term):
                # Prefer the complete visible URL; matching only the host and path
                # leaves the scheme drawn in the PDF but outside the clickable area.
                terms=[uri,term] if not uri.lower().startswith('mailto:') else [term]
                if re.match(r'^doi\.org/10\.\d{4,9}/',term,re.I):terms.append(term.split('/',1)[1])
                if re.fullmatch(r'www\.[\w.-]+/?',term,re.I):terms.append(term[4:].rstrip('/'))
                for literal in terms:
                    if literal.casefold() not in src.casefold():continue
                    matches=target.search_for(literal,clip=panel)
                    unlinked=[m for m in matches if not any(l.get('uri')==uri and l['from'].intersects(m) for l in existing)]
                    if len(unlinked)==1:
                        found=unlinked;break
                    if len(matches)==1:
                        found=matches;break
                if not found and re.match(r'^https?://refhub\.elsevier\.com/[^/]+/sref\d+$',uri,re.I):
                    author=re.match(r'^(.{8,170}?\((?:19|20)\d{2}[a-z]?\))',src)
                    if author and re.match(r'^[A-ZÀ-Ž]',author[1]) and ',' in author[1]:
                        found=target.search_for(author[1],clip=panel)
            if len(found)==1:
                region=found[0]
            else:
                # Fallback ONLY for fixed-position publisher badges (CrossMark) or
                # non-URL journal masthead/footer labels in the extreme page margin.
                uri_low = uri.lower()
                is_badge = 'crossmark.crossref.org' in uri_low
                is_margin_label = (
                    bool(src) and len(src) <= 60
                    and box.height <= 16.0
                    and (box.y0 >= source.rect.height * 0.93 or box.y1 <= source.rect.height * 0.06)
                    and not uri_low.startswith('mailto:')
                    and 'doi.org/' not in uri_low
                    and 'refhub.elsevier.com' not in uri_low
                    and 'http' not in src.lower()
                    and '@' not in src
                )
                if is_margin_label and target.get_textbox(region).strip():
                    pass
                elif is_badge:
                    b = target.get_pixmap(matrix=pdf.Matrix(2,2), clip=region, colorspace=pdf.csGRAY, alpha=False)
                    if not (b.samples and min(b.samples) < 245):
                        continue
                else:
                    continue
        if any(region.intersects(l['from']) and l.get('uri')!=uri for l in existing):continue
        if any(l.get('uri')==uri and l['from'].intersects(region) for l in existing):continue
        record={'kind':pdf.LINK_URI,'from':region,'uri':uri};target.insert_link(record);existing.append(record);added+=1
    return added
