import json
from pathlib import Path
from zipfile import ZipFile

from linguafloat.latex_project import PRESETS
from linguafloat.latex_queue import Task, convert, history


def test_no_tool_keeps_source_and_never_reuses_preview(tmp_path, monkeypatch):
    cache=tmp_path/'cache'; cache.mkdir(); (cache/'manuscript.json').write_text(json.dumps({'body':'A local manuscript.'}))
    task=Task('sample',{'identity':'test'},PRESETS['PRB'],cache); results=tmp_path/'results'
    monkeypatch.setenv('PATH',''); stages=[]
    first=convert(task,(),results,stages.append)
    assert first.status=='已导出工程，未编译' and 'latexmk' in first.detail
    assert first.archive.exists() and not first.pdf.exists()
    with ZipFile(first.archive) as z: assert 'body.tex' in z.namelist() and 'main.pdf' not in z.namelist()
    assert stages==['生成工程','编译预览','保存工程']
    second=convert(task,(),results,lambda _:None); assert second.folder!=first.folder
    first.folder.rename(tmp_path/'moved'); assert first in history(results) and not first.archive.exists()


def test_unconfirmed_external_pdf_not_runnable_and_changing_options_invalidates_result(tmp_path):
    t=Task('external.pdf',{'path':str(tmp_path/'external.pdf')},PRESETS['PRL'],tmp_path)
    t.reset(); assert t.state=='待确认'; t.spec['scope']='right'; t.result='old'; t.reset()
    assert t.state=='待处理' and t.result is None
