from pathlib import Path
from types import SimpleNamespace
import pytest
import pymupdf as pdf

from linguafloat.document_references import pdf_boundary,reference_page_only
from linguafloat.document_core import JobControl


def test_single_flush_left_author_year_citation_split_over_gutter(monkeypatch):
    # Use the actual partial citation, footer and independently headed next section.
    paths=list(Path('D:/翻译测试资料/生物').glob('26_Deehan_*.pdf'))
    if not paths:pytest.skip('local regression paper unavailable')
    from babeldoc.docvision.doclayout import OnnxModel
    monkeypatch.setattr(OnnxModel,'from_pretrained',lambda:SimpleNamespace(predict=lambda *a,**k:[SimpleNamespace(names={},boxes=[])]))
    with pdf.open(paths[0]) as doc:
        boundary=pdf_boundary(doc,JobControl(),lambda _:None)
        assert boundary and boundary['page']==13
        assert all(reference_page_only(boundary,i) for i in (14,15,16))
        assert not boundary['page_boxes'].get('17')
