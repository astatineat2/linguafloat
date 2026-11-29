"""Render only application-generated TeX. Imported examples are data, never executable input."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import NamedTemporaryFile
from zipfile import ZipFile, ZIP_DEFLATED


@dataclass(frozen=True)
class Template:
    key: str
    preamble: str
    engine: str
    name: str = ''
    library_id: str = ''

    @property
    def label(self):
        return self.name or self.key


PRESETS = {'通用学术': Template('通用学术', r'\documentclass[UTF8,12pt]{ctexart}', 'xelatex'),
           **{k: Template(k, rf'\documentclass[aps,{k.lower()},reprint]{{revtex4-2}}', 'pdflatex') for k in ('PRB','PRL')}}
PRESETS['JPCM'] = Template('JPCM',r'\documentclass{iopjournal}','pdflatex')
PACKAGES = {'amsmath','amssymb','graphicx','hyperref','geometry','booktabs','fontenc','inputenc','babel','ctex'}
CLASS_OPTIONS = {'10pt','11pt','12pt','a4paper','letterpaper','twocolumn','onecolumn','twoside','oneside','UTF8'}
DIMENSION = r'(?:margin|top|bottom|left|right)\s*=\s*\d+(?:\.\d+)?(?:mm|cm|in|pt)'


def _directives(pre):
    """Ignore commands nested in macro bodies. Only read literal top-level arguments."""
    depth = 0
    for token in re.finditer(r'\\[A-Za-z@]+|\\.|[{}]',pre):
        name=token[0]
        if name=='{': depth+=1
        elif name=='}': depth-=1
        elif depth==0: yield name[1:],token.end()
        if depth<0: raise ValueError('导言区括号不匹配。')
    if depth: raise ValueError('导言区括号不匹配。')


def import_template(path):
    path = Path(path)
    if path.suffix.lower() != '.tex' or path.stat().st_size > 2_000_000:
        raise ValueError('请选择小于 2 MB 的 .tex 主文件。')
    text = re.sub(r'(?<!\\)%[^\n]*', '', path.read_text(encoding='utf-8-sig'))
    pre, sep, body = text.partition(r'\begin{document}')
    cls = re.search(r'\\documentclass\s*(?:\[([^\]]*)\])?\s*\{([\w.-]+)\}', pre)
    if not cls or not sep or r'\end{document}' not in body:
        raise ValueError('无法识别文档类或正文边界。请选择完整主文件。')
    opts = [s.strip() for s in (cls[1] or '').split(',') if s.strip()]
    name = cls[2]
    for dep in re.findall(r'\\(?:input|include)\s*\{([^{}]+)\}', text):
        f = Path(dep)
        if f.anchor or '..' in f.parts or not (path.parent/(dep if f.suffix else dep+'.tex')).is_file():
            raise ValueError('缺少或不支持外部子文件：'+dep)
    if name not in ('article','ctexart','revtex4-2','iopjournal'):
        raise ValueError(f'{name}.cls：缺少或不支持此文档类。')
    directives=list(_directives(pre)); packages={}; geometry=[]; omitted=[]; macros=[]
    if sum(cmd=='documentclass' for cmd,_ in directives)!=1 or not any(cmd=='documentclass' and end==cls.start()+len(r'\documentclass') for cmd,end in directives):
        raise ValueError('无法唯一识别顶层文档类。')
    for cmd,end in directives:
        if cmd in ('usepackage','RequirePackage','geometry'):
            args=re.compile(r'\s*(?:\[([^\]]*)\])?\s*\{([^{}]*)\}').match(pre,end)
            if not args: raise ValueError('无法静态确认依赖或版式：'+cmd)
            if cmd=='geometry': geometry.extend(args[2].split(',')); continue
            for pkg in map(str.strip,args[2].split(',')):
                if not re.fullmatch('[a-zA-Z0-9_-]+',pkg): raise ValueError('无法静态确认宏包名称。')
                packages[pkg]=True
                if pkg=='geometry' and args[1]: geometry.extend(args[1].split(','))
                elif args[1]: omitted.append(pkg+'['+args[1]+']')
        elif cmd in ('newcommand','renewcommand','providecommand','def','DeclareMathOperator','newenvironment'):
            macro=re.compile(r'\*?\s*\{?\s*(\\?[a-zA-Z@]+)').match(pre,end)
            macros.append(macro[1] if macro else cmd)
        elif cmd.startswith('if') or cmd in ('else','fi','catcode'):
            raise ValueError('导言区含条件或动态排版，无法安全提取。')
        elif cmd not in ('documentclass','title','author','date','input','include'):
            omitted.append('\\'+cmd)
    if len(packages)>60: raise ValueError('宏包过多，无法确认依赖。')
    lookup=shutil.which('kpsewhich')
    for dep in (name+'.cls',*(pkg+'.sty' for pkg in packages)):
        known=dep.removesuffix('.sty') in PACKAGES or dep in ('article.cls','ctexart.cls','revtex4-2.cls')
        if not (path.parent/dep).is_file() and not ((not lookup and known) or (lookup and run([lookup,dep],None,5).returncode==0)):
            raise ValueError('缺少模板依赖：'+dep)
    kept={}; journal=name in ('revtex4-2','iopjournal')
    for setting in map(str.strip,geometry):
        if not journal and re.fullmatch(DIMENSION,setting):
            k,v=map(str.strip,setting.split('=')); kept[k]=v
        else: omitted.append(setting)
    omitted.extend(pkg for pkg in packages if pkg not in ('amsmath','amssymb','graphicx','hyperref','booktabs') and not (pkg=='geometry' and kept))
    accepted_opts={'aps','prb','prl','reprint'} if journal else CLASS_OPTIONS
    omitted.extend(o for o in opts if o not in accepted_opts)
    notes='不带入范文内容。'
    if macros: notes+=f' 未采用 {len(macros)} 个宏或环境：'+ '、'.join(macros)+'。'
    if omitted: notes+=' 未沿用的设置：'+'、'.join(dict.fromkeys(omitted))+'。'
    if not lookup: notes+=' 本机未核验标准 TeX 包是否已安装。'
    if name=='iopjournal': return PRESETS['JPCM'], '匹配 JPCM（iopjournal），仅导出源码。'+notes
    if name == 'revtex4-2':
        matches = [k for k in ('PRB','PRL') if k.lower() in opts]
        if len(matches) != 1: raise ValueError('REVTeX 期刊选项不明确，请直接选择 PRB 或 PRL。')
        return PRESETS[matches[0]], f'匹配 {matches[0]}：采用 REVTeX 的 APS、{matches[0]}、reprint 版式。'+notes
    options = ','.join(o for o in opts if o in CLASS_OPTIONS)
    preamble = '\\documentclass'+('['+options+']' if options else '')+'{'+name+'}'
    applied = ','.join(f'{k}={v}' for k,v in kept.items())
    if applied: preamble+='\n\\usepackage['+applied+']{geometry}'
    return Template('custom',preamble,'xelatex'), '已识别：'+'，'.join(x for x in (name,'双栏' if 'twocolumn' in opts else '',options,applied) if x)+'。'+notes


def escape(text):
    return ''.join({'\\':r'\textbackslash{}','~':r'\textasciitilde{}','^':r'\textasciicircum{}',
                    **{c:'\\'+c for c in '#%{}$_&'}}.get(c,c) for c in str(text) if c in '\n\t' or ord(c)>=32)


def render(m, template, root, assets=None):
    root=Path(root); root.mkdir(parents=True, exist_ok=False)
    pre=template.preamble+'\n'+r'\usepackage{graphicx,amsmath,amssymb,booktabs,hyperref}'
    text='\n'.join(str(m.get(k,'')) for k in ('title','author','abstract','body','refs'))
    engine=template.engine
    if re.search(r'[\u3400-\u9fff]',text) and 'ctexart' not in pre:
        pre+='\n'+r'\usepackage[UTF8]{ctex}'; engine='xelatex'
    # Text recovered from a PDF can contain literal mathematical Unicode outside a
    # math environment. Keep the codepoint (especially U+2206 vs Greek U+0394).
    symbols=sorted(set(re.findall(r'[Α-Ωα-ωϑϕϵ∂∆∇∈∉∑√∞∫≈≠≤≥→↔]',text)))
    if symbols:
        engine='xelatex'
        pre+='\n'+r'\usepackage{fontspec,newunicodechar}'+'\n'+r'\newfontfamily\LFsymbolfont{Latin Modern Math}'
        for sym in symbols:
            pre+='\n'+r'\newunicodechar{'+sym+r'}{\ifmmode\text{\LFsymbolfont\symbol{"'+format(ord(sym),'X')+r'}}\else{\LFsymbolfont\symbol{"'+format(ord(sym),'X')+r'}}\fi}'
    title=m.get('title',''); author=m.get('author',''); abstract=m.get('abstract','')
    front='\n'.join([r'\title{'+title+'}',r'\author{'+author+'}']+([] if template.key in ('PRB','PRL') else [r'\date{}']))
    ab='\n\\begin{abstract}\n'+abstract+'\n\\end{abstract}\n' if abstract else ''
    start=(front+ab+'\n\\maketitle' if template.key in ('PRB','PRL') else front+'\n\\maketitle'+ab) if title or author or abstract else ''
    end='\n\\input{references.tex}' if m.get('refs') else ''
    if m.get('bib'):
        (root/'references.bib').write_text(m['bib'],encoding='utf-8')
        end=('' if template.key in ('PRB','PRL') else '\n\\bibliographystyle{plain}')+'\n\\bibliography{references}'
    if template.key=='JPCM':
        start=r'\articletype{Paper}'+'\n'+(r'\title{'+title+'}\n' if title else '')+(r'\author{'+author+'}\n' if author else '')+ab
    if m.get('refs'): (root/'references.tex').write_text(m['refs'],encoding='utf-8')
    (root/'main.tex').write_text(pre+'\n\\begin{document}\n'+start+'\n\\input{body.tex}'+end+'\n\\end{document}\n',encoding='utf-8')
    (root/'body.tex').write_text(m['body'],encoding='utf-8')
    if assets and Path(assets).is_dir(): shutil.copytree(assets,root/'assets')
    (root/'REVIEW.txt').write_text('\n'.join(dict.fromkeys(m.get('issues',[]))) or '没有记录到需核对项；不代表学术内容已校对。',encoding='utf-8')
    (root/'README.txt').write_text(f'模板：{template.label}\n编译入口 main.tex，使用 {engine}。\nlatexmk -norc -{ "pdf" if engine=="pdflatex" else "xelatex"} main.tex\n编辑 body.tex。需要核对的内容见 REVIEW.txt。\n',encoding='utf-8')
    return engine


def run(args,cwd,timeout):
    return subprocess.run(args,cwd=cwd,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout,
                          creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),stdin=subprocess.DEVNULL)


def compile_project(root,engine):
    mk=shutil.which('latexmk'); exe=shutil.which(engine)
    if not mk or not exe: raise ValueError(f'未编译，暂无排版预览：缺少 latexmk 或 {engine}。')
    # MiKTeX may auto-install missing packages. Only the offline-tested distribution is enabled.
    if 'TeX Live' not in run([exe,'--version'],None,15).stdout: raise ValueError('此 TeX 发行版尚未验证离线预览；可导出源码。')
    args=[mk,'-norc','-xelatex' if engine=='xelatex' else '-pdf','-interaction=nonstopmode','-halt-on-error','-file-line-error','-latexoption=-no-shell-escape','main.tex']
    p=run(args,root,120); log=root/'main.log'; msg=log.read_text(encoding='utf8',errors='replace') if log.exists() else p.stdout+p.stderr
    if p.returncode or not (root/'main.pdf').is_file():
        detail=next((s for s in msg.splitlines() if re.search(r'(^!|:\d+:|not found|Error:)',s,re.I)),(p.stderr or p.stdout)[-400:])
        raise ValueError('编译失败：'+detail)
    warnings=list(dict.fromkeys(line for line in msg.splitlines() if 'Missing character:' in line or re.search(r'(?:undefined (?:references|citations)|(?:Citation|Reference).*undefined)',line,re.I)))
    if warnings:
        with (root/'REVIEW.txt').open('a',encoding='utf8') as review: review.write('\n本次编译提示：\n'+'\n'.join(warnings)+'\n')
        return 'PDF 已生成，有缺失字形，请核对成品' if any('Missing character' in w for w in warnings) else 'PDF 已生成，引用待核对'
    return '编译通过'


def save_zip(root,destination):
    dest=Path(destination); root=Path(root)
    if dest.exists(): raise FileExistsError('目标已存在，请另选文件名。')
    with NamedTemporaryFile(dir=dest.parent,delete=False) as f: tmp=Path(f.name)
    try:
        with ZipFile(tmp,'w',ZIP_DEFLATED) as z:
            for p in sorted(root.rglob('*')):
                if p.is_file() and (p.relative_to(root).parts[0]=='assets' or p.name in {'main.tex','body.tex','references.tex','references.bib','REVIEW.txt','README.txt','main.pdf'}): z.write(p,p.relative_to(root))
        if os.name=='nt': os.rename(tmp,dest)
        else: os.link(tmp,dest)
    finally: tmp.unlink(missing_ok=True)
