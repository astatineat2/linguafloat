"""Local document-runtime entry point; recover the manuscript once, independently of its template."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import sys
from uuid import uuid4
from urllib.parse import urlsplit
from zipfile import ZipFile

if __name__ == '__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from linguafloat.latex_project import escape, run


def graphic(data, folder):
    from PIL import Image
    with Image.open(io.BytesIO(data)) as im:
        if im.width*im.height > 60_000_000: raise ValueError('图片过大，未能安全转换。')
        name=hashlib.sha256(data).hexdigest()[:24]+'.png'; folder.mkdir(exist_ok=True)
        if not (folder/name).exists(): im.convert('RGBA' if 'A' in im.getbands() else 'RGB').save(folder/name)
    return r'\includegraphics[width=0.92\linewidth,height=0.65\textheight,keepaspectratio]{assets/'+name+'}'


def link(label,url):
    if urlsplit(url).scheme not in ('https','http','mailto') or re.search(r'[\\{}\s\^~\x00-\x1f]',url): return label
    return r'\href{'+re.sub(r'([%#&_$])',r'\\\1',url)+'}{'+label+'}'


def grid(rows):
    n=max(map(len,rows),default=0)
    if not n: return ''
    return '\n\\begin{center}\n\\begin{tabular}{'+('l'*n)+'}\n\\toprule\n'+' \\\\\n'.join(' & '.join(r+['']*(n-len(r))) for r in rows)+' \\\\\n\\bottomrule\n\\end{tabular}\n\\end{center}\n'


def from_manifest(m, z, target):
    doc={'issues':[]}; blocks=[]
    for page in m['pages']:
        n=page['source_page']; blocks.append(f'% Source page {int(n)}')
        if m.get('issues',{}).get(str(n-1)): doc['issues'].append(f'第 {n} 页：底稿记录有未译区域。')
        for b in page['blocks']:
            if b['kind']=='table': blocks.append(grid([[escape(v) for v in row] for row in b['rows']])); continue
            if b['kind']=='image':
                blocks.append(graphic(z.read(b['asset']),target)); doc['issues'].append(f'第 {n} 页图像或公式保留为图，请核对题注与位置。'); continue
            parts=[]
            for r in b['runs']:
                if 'asset' in r: parts.append(graphic(z.read(r['asset']),target)); doc['issues'].append(f'第 {n} 页：存在保留为图的字形。'); continue
                s=escape(r['text']); flags=r.get('flags',0)
                for enabled,cmd in ((flags&2,'textit'),(flags&16,'textbf'),(flags&1,'textsuperscript'),(r.get('subscript'),'textsubscript')):
                    if enabled: s='\\'+cmd+'{'+s+'}'
                parts.append(link(s,r['uri']) if r.get('uri') else s)
            s=''.join(parts); role=b.get('word_role')
            key={'main_title':'title','author':'author','abstract':'abstract'}.get(role)
            if key and key not in doc: doc[key]=s; continue
            cmd={'heading1':'section','heading2':'subsection','heading3':'subsubsection'}.get(role,'section' if b['kind']=='heading' else None)
            blocks.append('\\'+cmd+'*{'+s+'}' if cmd else s)
    doc['body']='\n\n'.join(blocks); return doc


def pdf_source(spec, target):
    import pymupdf as fitz
    from linguafloat import document_export as de
    from tempfile import TemporaryFile
    info=spec.get('info',{}); identity=spec.get('identity'); outs=list(map(Path,info.get('outputs',[])))
    if de._matching_manuscript(identity,info,outs):
        with ZipFile(outs[0].parent/de.MANUSCRIPT) as z: return from_manifest(de._read_manifest(z,identity),z,target)
    if not spec.get('path') and not any(p.is_file() and p.suffix.lower()=='.pdf' for p in outs):
        word=next((p for p in outs if p.is_file() and p.suffix.lower()=='.docx'),None)
        if word: return word_source(word,target,spec.get('pandoc'))
    source=Path(spec['path']) if spec.get('path') else de._pdf_input(info)
    with fitz.open(source) as pdf, TemporaryFile() as tmp:
        if pdf.needs_pass: raise ValueError('PDF 已加密。')
        pages=[]; seen=set(); notes=[]
        with ZipFile(tmp,'w') as z:
            for n,p,clip in de._pdf_pages(pdf,source,identity,spec.get('scope','history')):
                if not p.get_text('text',clip=clip).strip() and (p.get_images() or p.get_drawings()): raise ValueError(f'第 {n} 页无可恢复文本，扫描件不支持自动转换。')
                blocks=de._page(p,[],[],z,seen,clip=clip)
                pages.append(dict(source_page=n,blocks=blocks))
                # A searchable page can still contain diagrams made only of paths.
                if p.get_drawings():
                    target.mkdir(exist_ok=True); name=f'page-{len(pages)}.png'
                    p.get_pixmap(matrix=fitz.Matrix(1.5,1.5),clip=clip).save(target/name)
                    notes.append(f'原第 {n} 页：矢量图或表格线请对照 assets/{name}；非可编辑结构。')
        if not any(b.get('runs') for p in pages for b in p['blocks']): raise ValueError('没有可验证的正文。')
        with ZipFile(tmp) as z: doc=from_manifest({'pages':pages},z,target)
    doc['issues']+=notes+['PDF 恢复：请核对阅读顺序、公式、图表、标题层级和静态引文。']; return doc


MATH_COMMANDS=set('frac dfrac tfrac sqrt sum prod int iint lim sin cos tan exp log ln min max left right big Big bigg Bigg mathrm mathit mathbf mathcal mathbb text operatorname boldsymbol vec hat bar overline dot ddot times cdot pm mp le leq ge geq neq approx equiv sim propto infty partial nabla to rightarrow leftarrow langle rangle lvert rvert lVert rVert ldots cdots quad qquad alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu nu xi pi rho sigma tau upsilon phi varphi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega'.split())


def word_source(path, target, pandoc):
    local=Path(os.getenv('LOCALAPPDATA',''))/'Pandoc'/'pandoc.exe'
    tool=pandoc or shutil.which('pandoc') or (str(local) if local.is_file() else None)
    if not tool: raise ValueError('读取 Word 需要本地 Pandoc，请选择 pandoc.exe。PDF 和历史底稿不需要 Pandoc。')
    p=run([tool,'--sandbox','--from=docx+styles+citations','--to=json',str(path)],None,90)
    if p.returncode: raise ValueError('Pandoc 读取 Word 失败：'+p.stderr[-500:])
    data=json.loads(p.stdout); doc={'issues':[]}; issues=doc['issues']; refs={}; cited=set(); marker=uuid4().hex
    def text(o):
        if isinstance(o,list): return ''.join(map(text,o))
        if not isinstance(o,dict): return ''
        return o.get('c','') if o.get('t') in ('Str','MetaString') else ' ' if o.get('t') in ('Space','SoftBreak') else text(o.get('c',[]))
    def refkey(s): return 'ref'+hashlib.sha256(s.encode()).hexdigest()[:16]
    def nodes(o):
        if isinstance(o,list):
            for i in o: yield from nodes(i)
        elif isinstance(o,dict):
            yield o
            for v in o.values(): yield from nodes(v)
    bib={}
    for item in data['meta'].get('references',{}).get('c',[]):
        fields=item.get('c',{}); ident=text(fields.get('id')); title=text(fields.get('title'))
        if not ident or not title: continue
        info={'title':title}; authors=[]
        for who in fields.get('author',{}).get('c',[]):
            person=who.get('c',{}); authors.append(text(person.get('literal')) or ', '.join(filter(None,[text(person.get('family')),text(person.get('given'))])))
        if authors: info['author']=' and '.join(authors)
        for src,dst in [('container-title','journal'),('DOI','doi'),('volume','volume'),('issue','number'),('page','pages'),('publisher','publisher')]:
            if val:=text(fields.get(src)): info[dst]=val
        if year:=re.search(r'\b\d{4}\b',str(fields.get('issued',''))): info['year']=year[0]
        kind={'article-journal':'article','book':'book'}.get(text(fields.get('type')),'misc')
        bib[ident]='@'+kind+'{'+refkey(ident)+',\n'+',\n'.join('  '+k+' = {'+escape(v)+'}' for k,v in info.items())+'\n}'
    citations=[o['c'][0] for o in nodes(data['blocks']) if o.get('t')=='Cite']; dynamic=bool(citations) and all(group and all(c.get('citationId') in bib and not c.get('citationSuffix') and not c.get('citationPrefix') and c.get('citationMode',{}).get('t')=='NormalCitation' for c in group) for group in citations)
    if dynamic: doc['bib']='\n\n'.join(bib.values())+'\n'
    else:
        # In citations mode Pandoc suppresses field-generated reference lists. Fall back
        # to the displayed Word content as a unit if even one link cannot be rebuilt.
        visible=run([tool,'--sandbox','--from=docx+styles','--to=json',str(path)],None,90)
        if visible.returncode: raise ValueError('无法核对 Word 中显示的参考文献。')
        data=json.loads(visible.stdout)
    with ZipFile(path) as z:
        def rec(o):
            if isinstance(o,list): return ''.join(rec(i) for i in o)
            if not isinstance(o,dict): return ''
            t=o.get('t'); c=o.get('c',[])
            if t in ('Str','MetaString'): return escape(c)
            if t in ('Space','SoftBreak','LineBreak'): return ' '
            if t in ('Para','Plain','MetaInlines','MetaBlocks'): return rec(c)+('\n\n' if t in ('Para','Plain') else '')
            if t=='Header': return '\\'+['section','subsection','subsubsection'][min(3,max(1,c[0]))-1]+'{'+rec(c[-1])+'}\n\n'
            if t in ('Emph','Strong','Subscript','Superscript','SmallCaps','Underline'): return '\\'+{'Emph':'emph','Strong':'textbf','Subscript':'textsubscript','Superscript':'textsuperscript','SmallCaps':'textsc','Underline':'underline'}[t]+'{'+rec(c)+'}'
            if t in ('Div','Span'):
                style=dict(c[0][2]).get('custom-style','').casefold(); key={'title':'title','author':'author','abstract':'abstract','标题':'title','作者':'author','摘要':'abstract'}.get(style)
                value=rec(c[1]); ident=c[0][0]
                if style=='abstract title' and value.strip().casefold() in ('abstract','摘要'): return ''
                if ident.startswith('ref-') and value.strip(): refs[ident]=value.strip(); return '\n'+marker+'LFREFENTRY'+refkey(ident)+'END\n'
                if key and key not in doc: doc[key]=value.strip(); return ''
                return value
            if t=='Link':
                dest=c[-1][0]; label=rec(c[1]);
                if dest.startswith('#ref-'):
                    cited.add(dest[1:]); return marker+'LFCITE'+refkey(dest[1:])+'END'+label+marker+'LFCITEEND'
                return link(label,dest)
            if t=='Image':
                name=c[-1][0]; member='word/'+name.removeprefix('word/')
                if member in z.namelist() and member.startswith('word/media/'):
                    try: return graphic(z.read(member),target)
                    except (OSError,ValueError): pass
                raise ValueError('未能离线恢复 Word 中的图片：'+name+'；未生成缺图稿件。')
            if t=='Figure':
                cap=rec(c[1][1]).strip(); return '\n\\begin{figure}[htbp]\n\\centering\n'+rec(c[-1]).strip()+('\n\\caption{'+cap+'}' if cap else '')+'\n\\end{figure}\n'
            if t=='Math':
                eq=c[1]; commands=re.findall(r'\\([A-Za-z]+)',eq)
                if set(commands)<=MATH_COMMANDS and not re.search(r'[%#&\x00-\x1f]|\^\^|\\[^A-Za-z ,;:!{}|]',eq) and eq.count('{')==eq.count('}'):
                    return ('\\['+eq+'\\]' if c[0]['t']=='DisplayMath' else '$'+eq+'$')
                issues.append('复杂公式以可复制的原始数学串保留：'+eq[:140]); return r'\texttt{'+escape(eq)+'}'
            if t=='Table':
                rows=[*c[3][1],*[row for body in c[4] for row in body[2]+body[3]],*c[5][1]]
                cap=rec(c[1][1]).strip(); merged=any(cell[2:4]!=[1,1] for row in rows for cell in row[1]);
                if merged: issues.append('合并单元格已展平，请对照 Word 原表。')
                value=grid([[rec(cell[-1]).strip() for cell in row[1]] for row in rows]); return ('\n\\begin{table}[htbp]\n\\caption{'+cap+'}\n'+value+'\\end{table}\n') if cap else value
            if t in ('OrderedList','BulletList'):
                env='enumerate' if t=='OrderedList' else 'itemize'; items=c[1] if t=='OrderedList' else c
                return '\n\\begin{'+env+'}\n'+''.join('\\item '+rec(i) for i in items)+'\\end{'+env+'}\n'
            if t=='Note': return '\\footnote{'+rec(c).strip()+'}'
            if t=='Cite' and dynamic: return r'\cite{'+','.join(refkey(k['citationId']) for k in c[0])+'}'
            if t=='Cite': issues.append('保留 Word 所显示的引文；未确认关联，不自动重编号。'); return rec(c[-1])
            if t in ('Code','CodeBlock'): return r'\texttt{'+escape(c[-1])+'}'
            if t=='Quoted': return '“'+rec(c[-1])+'”'
            issues.append('需对照 Word 原稿：'+str(t)); return escape(text(o))
        for k in ('title','author','abstract'):
            if k in data['meta']:
                x=data['meta'][k]; doc[k]=(', '.join(rec(i) for i in x['c']) if x['t']=='MetaList' else rec(x)).strip()
        body=rec(data['blocks'])
    if not dynamic and refs and cited and cited==refs.keys():
        for k,v in refs.items():
            body=body.replace(marker+'LFREFENTRY'+refkey(k)+'END',''); body=re.sub(marker+'LFCITE'+refkey(k)+'END.*?'+marker+'LFCITEEND',lambda _:r'\cite{'+refkey(k)+'}',body,flags=re.S)
        doc['refs']='\\begin{thebibliography}{99}\n'+'\n'.join('\\bibitem{'+refkey(k)+'} '+v for k,v in refs.items())+'\n\\end{thebibliography}'
    else:
        for k,v in refs.items(): body=body.replace(marker+'LFREFENTRY'+refkey(k)+'END',v)
        body=re.sub(marker+r'LFCITEref[0-9a-f]{16}END(.*?)'+marker+'LFCITEEND',r'\1',body,flags=re.S)
        if not dynamic: issues.append('没有可核对的动态引文关系时，保留原引用和文献顺序。')
    doc['body']=body; return doc


def recover(spec, folder):
    path=Path(spec.get('path','')); assets=folder/'assets'
    doc=word_source(path,assets,spec.get('pandoc')) if path.suffix.lower()=='.docx' else pdf_source(spec,assets)
    if not (doc['body'].strip() or doc.get('title')): raise ValueError('稿件中没有可编辑文字。')
    (folder/'manuscript.json').write_text(json.dumps(doc,ensure_ascii=False),encoding='utf-8')


if __name__=='__main__':
    try:
        dest=Path(sys.argv[1]); recover(json.loads((dest/'request.json').read_bytes()),dest)
    except Exception as e:
        sys.stderr.buffer.write(str(e).encode('utf-8','replace')); sys.exit(1)
