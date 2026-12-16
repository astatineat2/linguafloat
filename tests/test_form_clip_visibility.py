from types import SimpleNamespace as NS

from linguafloat.document_form_clip import exclusion


def rect(a,b,c,d):
    return NS(x=a,y=b,x2=c,y2=d)


def glyph(box):
    return NS(box=box, visual_bbox=NS(box=box))


def test_same_resource_different_invocations_and_crossing_ink():
    ch=glyph(rect(40,22,46,29))
    assert exclusion(ch, rect(100,20,200,80), ()) == 'form-bbox'
    assert not exclusion(ch, rect(10,20,110,80), ())
    ch.visual_bbox.box=rect(44,24,101,30)
    assert not exclusion(ch, rect(100,20,200,80), ())
    assert not exclusion(ch, None, ())


def test_nested_clip_transformed_to_page_space_and_graphics_state_restore():
    poly=(('m',0,0),('l',10,0),('l',10,10),('l',0,10),('h',))
    clips=((poly,(0,2,-1,0,50,10),True),)
    scope=rect(0,0,100,100)
    assert exclusion(glyph(rect(5,10,10,15)),scope,clips)=='path-bounds'
    assert not exclusion(glyph(rect(39,12,42,15)),scope,clips)
    assert not exclusion(glyph(rect(5,10,10,15)),scope,())
    assert not exclusion(glyph(rect(5,10,10,15)),scope,(((('?',0,0),),(1,0,0,1,0,0),False),))
    assert not exclusion(glyph(rect(40,22,float('nan'),29)),scope,clips)


def test_native_parser_filters_before_paragraphs_but_keeps_visible_text(tmp_path):
    import pymupdf as pdf
    from babeldoc.format.pdf.parse_shared import build_parse_only_config
    from babeldoc.format.pdf.new_parser.native_parse import parse_prepared_pdf_with_new_parser_to_legacy_ir as parse
    from linguafloat.document_form_clip import visible_form_characters

    source=tmp_path/'nested.pdf'
    with pdf.open() as figure, pdf.open() as doc:
        p=figure.new_page(width=200,height=200)
        p.insert_text((20,30),'HIDDEN')
        x=p.get_contents()[-1]
        figure.update_stream(x,b'q 0 0 50 50 re W* n '+figure.xref_stream(x)+b' Q')
        p.insert_text((20,60),'VISIBLE')
        page=doc.new_page(width=400,height=400)
        page.insert_text((100,340),'BODY')
        for offset in (0,180):
            page.show_pdf_page(pdf.Rect(offset,0,offset+180,180),figure,0)
        doc.save(source)
    with pdf.open(source) as doc:
        from linguafloat.document_clip import _glyphs
        visible=''.join(c for c,_,_ in _glyphs(doc[0],doc[0].rect))
        assert 'HIDDEN' not in visible and visible.count('VISIBLE')==2
        config=build_parse_only_config(source,working_dir=tmp_path)
        def text():
            return ''.join(c.char_unicode for p in parse(source,config=config,doc_pdf=doc).page for c in p.pdf_character)
        baseline=text()
        evidence=[]
        with visible_form_characters(evidence):
            filtered=text()
        assert baseline.count('HIDDEN')==2
        assert filtered==baseline.replace('HIDDEN','')
        assert filtered.count('BODY')==1 and filtered.count('VISIBLE')==2
        assert sum(i['count'] for i in evidence)==12
