import pytest
import json
import sqlite3

from linguafloat.latex_project import import_template


def test_migrate_rename_and_builtin_alias(tmp_path):
    from linguafloat.latex_library import TemplateLibrary
    from linguafloat.latex_project import PRESETS
    db=tmp_path/'latex-templates.sqlite3'
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE templates(id TEXT PRIMARY KEY,name TEXT,recipe TEXT)')
        conn.execute('INSERT INTO templates VALUES(?,?,?)',('old','Old',json.dumps({'preset':'PRB'})))
    lib=TemplateLibrary(db); old=lib.load()['Old']; files=list(lib.folder.glob('*.json')); assert len(files)==1
    new=lib.rename(old,'组内投稿双栏'); assert list(lib.folder.glob('*.json'))==files and new.key=='PRB'
    alias=lib.rename(PRESETS['PRB'],'物理评论B'); assert alias.key=='PRB' and alias.preamble==old.preamble
    before={f:f.read_bytes() for f in lib.folder.iterdir()}
    with pytest.raises(ValueError,match='同名'): lib.rename(new,alias.label)
    assert before=={f:f.read_bytes() for f in lib.folder.iterdir()}
    assert set(TemplateLibrary(db).load())=={new.label,alias.label}


def test_named_template_survives_sample_and_duplicate_is_atomic(tmp_path):
    from linguafloat.latex_library import TemplateLibrary
    path=tmp_path/'A.tex'; path.write_text(r'\documentclass[twocolumn]{article}\usepackage{geometry}\geometry{margin=21mm}\newcommand{\sample}{SECRET}\begin{document}SECRET\end{document}')
    preset,note=import_template(path); assert 'margin=21mm' in preset.preamble and 'sample' in note
    lib=TemplateLibrary(tmp_path/'db'); lib.add('课题组双栏稿',preset); path.unlink()
    with pytest.raises(ValueError,match='同名'): lib.add(' 课题组双栏稿 ',preset)
    with pytest.raises(ValueError,match='同名'): lib.add('prb',preset)
    saved=TemplateLibrary(tmp_path/'db').load(); assert list(saved)==['课题组双栏稿']
    t=saved['课题组双栏稿']; assert t.key=='custom' and t.label=='课题组双栏稿' and 'SECRET' not in t.preamble


def test_matched_preset_does_not_bypass_processing(tmp_path):
    path=tmp_path/'example.tex'; path.write_text(r'\documentclass[aps,prb,reprint]{revtex4-2}\usepackage{absentlfpackage}\begin{document}TEXT\end{document}')
    with pytest.raises(ValueError,match='absentlfpackage.sty'): import_template(path)
