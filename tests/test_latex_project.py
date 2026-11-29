from zipfile import ZipFile
import pytest
from linguafloat.latex_project import import_template, render, save_zip


def test_template_a_is_not_article_b(tmp_path):
    source = tmp_path / 'A.tex'
    source.write_text(r'\documentclass[prl,aps,reprint]{revtex4-2}\begin{document}\title{Secret A}\maketitle SECRET\end{document}')
    preset, notes = import_template(source)
    assert preset.key == 'PRL'
    root = tmp_path / 'project'
    render({'title': 'Second paper', 'body': 'Body B', 'issues': []}, preset, root)
    save_zip(root, tmp_path / 'B.zip')
    with ZipFile(tmp_path / 'B.zip') as z:
        main = z.read('main.tex')
        assert b'prl' in main and b'Second paper' in main and b'Secret A' not in main
        assert b'Body B' in z.read('body.tex')
    with pytest.raises(FileExistsError):
        save_zip(root, tmp_path / 'B.zip')


def test_extract_geometry_not_sample_or_commands(tmp_path):
    path = tmp_path / 'layout.tex'
    path.write_text(r'\documentclass[twocolumn]{article}\usepackage[margin=22mm]{geometry}\begin{document}SECRET\end{document}')
    p, _ = import_template(path)
    assert p.key == 'custom' and 'margin=22mm' in p.preamble and 'SECRET' not in p.preamble
    path.write_text(r'\documentclass{myjournal}\begin{document}X\end{document}')
    with pytest.raises(ValueError, match=r'myjournal\.cls'):
        import_template(path)


def test_pdf_side_and_scan_fallback(tmp_path):
    import pymupdf as fitz
    from linguafloat.latex_manuscript import pdf_source
    pdf=tmp_path/'two.pdf'
    with fitz.open() as d:
        page=d.new_page(width=520,height=250); page.insert_text((30,80),'Original witness'); page.insert_text((300,80),'Selected witness'); d.save(pdf)
    doc=pdf_source({'path':str(pdf),'scope':'right'},tmp_path/'assets')
    assert 'Selected witness' in doc['body'] and 'Original witness' not in doc['body']
    scan=tmp_path/'scan.pdf'
    with fitz.open(pdf) as d, fitz.open() as s:
        p=s.new_page(); p.insert_image(p.rect,pixmap=d[0].get_pixmap()); s.save(scan)
    with pytest.raises(ValueError,match='扫描'):
        pdf_source({'path':str(scan),'scope':'all'},tmp_path/'assets')


def test_scientific_unicode_keeps_the_original_codepoints(tmp_path):
    from linguafloat.latex_project import PRESETS
    body='角度 θ，增量 ∆ ≈ 0.1 mm，γ 和 π。'
    project=tmp_path/'paper'; assert render({'body':body},PRESETS['PRB'],project)=='xelatex'
    assert (project/'body.tex').read_text(encoding='utf8')==body
    assert 'Latin Modern Math' in (project/'main.tex').read_text(encoding='utf8')
