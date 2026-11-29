"""Persist a validated layout recipe, never a source path or imported TeX program."""
from contextlib import closing
from dataclasses import replace
import json
import os
import re
import sqlite3
from tempfile import NamedTemporaryFile
from time import time_ns
import unicodedata
from uuid import NAMESPACE_URL, uuid4, uuid5

from linguafloat.latex_project import CLASS_OPTIONS, DIMENSION, PRESETS, Template


def recipe(template):
    if template.key in PRESETS:
        return {'preset':template.key}
    match=re.fullmatch(r'\\documentclass(?:\[([\w,]+)\])?\{(article|ctexart)\}(?:\n\\usepackage\[([^\]]+)\]\{geometry\})?',template.preamble)
    if not match: raise ValueError('无法保存未标准化的版式。')
    return dict(cls=match[2], options=match[1].split(',') if match[1] else [], margins=match[3].split(',') if match[3] else [])


def restore(name, data):
    if 'preset' in data: return replace(PRESETS[data['preset']],name=name)
    cls,opts,margins=data['cls'],data['options'],data['margins']
    if cls not in ('article','ctexart') or not isinstance(opts,list) or not isinstance(margins,list) or not all(s in CLASS_OPTIONS for s in opts) or not all(re.fullmatch(DIMENSION,s) for s in margins):
        raise ValueError('模板库版式字段无效。')
    pre=r'\documentclass'+('['+','.join(opts)+']' if opts else '')+'{'+cls+'}'
    if margins: pre+='\n\\usepackage['+','.join(margins)+']{geometry}'
    return Template('custom',pre,'xelatex',name)


class TemplateLibrary:
    def __init__(self,path):
        self.path=path  # Legacy database is read only; filenames never depend on display names.
        self.folder=path.with_name('latex-templates')

    def _write(self,identity,name,record,created):
        self.folder.mkdir(parents=True,exist_ok=True)
        target=self.folder/(identity+'.json'); tmp=None
        try:
            with NamedTemporaryFile(mode='w',encoding='utf8',dir=self.folder,delete=False,suffix='.tmp') as f:
                tmp=f.name; json.dump(dict(version=1,name=name,recipe=record,created=created),f,ensure_ascii=False,indent=2)
                f.flush(); os.fsync(f.fileno())
            os.replace(tmp,target)
        finally:
            if tmp and os.path.exists(tmp): os.unlink(tmp)

    def _migrate(self):
        if not self.path.is_file(): return
        with closing(sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True)) as db:
            for order,key,name,raw in db.execute('SELECT rowid,id,name,recipe FROM templates ORDER BY rowid'):
                identity=uuid5(NAMESPACE_URL,'linguafloat:legacy:'+key).hex
                if not (self.folder/(identity+'.json')).exists():
                    data=json.loads(raw); restore(name,data); self._write(identity,name,data,order)

    def load(self):
        self._migrate(); entries=[]; names=set()
        for path in self.folder.glob('*.json'):
            data=json.loads(path.read_text(encoding='utf8')); name=data['name']; key=name.casefold()
            if data['version']!=1 or key in names: raise ValueError('模板库文件版本不支持或名称重复：'+path.name)
            names.add(key); t=replace(restore(name,data['recipe']),library_id=path.stem)
            if path.stem.startswith('builtin-') and (t.key not in PRESETS or path.stem!=self._builtin_id(t.key)):
                raise ValueError('内置模板标识不匹配：'+path.name)
            entries.append((data['created'],t))
        return {t.label:t for _,t in sorted(entries,key=lambda e:e[0])}

    @staticmethod
    def _builtin_id(key): return 'builtin-'+uuid5(NAMESPACE_URL,'linguafloat:builtin:'+key).hex

    def _name(self,name,identity):
        name=unicodedata.normalize('NFKC',name).strip(); key=name.casefold()
        if not 1<=len(name)<=64 or not name.isprintable(): raise ValueError('请输入 1 至 64 字的模板名称。')
        if any(k.casefold()==key and self._builtin_id(k)!=identity for k in PRESETS): raise ValueError('与内置模板同名，请换一个名称。')
        if any(t.label.casefold()==key and t.library_id!=identity for t in self.load().values()): raise ValueError('模板库中已有同名模板，请换一个名称。')
        return name

    def add(self,name,template):
        identity=uuid4().hex; name=self._name(name,identity); record=recipe(template)
        saved=replace(restore(name,record),library_id=identity); self._write(identity,name,record,time_ns()); return saved

    def rename(self,template,name):
        identity=template.library_id or self._builtin_id(template.key); name=self._name(name,identity)
        path=self.folder/(identity+'.json'); data=json.loads(path.read_text(encoding='utf8')) if path.exists() else None
        if not data and template.library_id: raise ValueError('模板文件已移动或删除，不能重命名。')
        record=data['recipe'] if data else recipe(template)
        saved=replace(restore(name,record),library_id=identity)
        self._write(identity,name,record,data['created'] if data else time_ns()); return saved
