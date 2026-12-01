import pymupdf as pdf


def test_complete_pmc_footer_not_a_partial_date_or_prose():
    from linguafloat.document_inline_publication import rows, write_row
    raw = 'Nat Microbiol. Author manuscript; available in PMC 2019 April 22.'
    with pdf.open() as doc:
        p = doc.new_page(width=612, height=792)
        p.insert_text((150, 200), raw, fontsize=8)
        p.insert_text((150, 690), raw.replace('April 22', 'April 31'), fontsize=8)
        p.insert_text((150, 720), raw, fontsize=8)
        row, = rows(p)
        assert row['raw'] == raw and row['baseline'] == 720
        write_row(p, row)
        assert '2019年4月22日' in ''.join(p.get_textbox(pdf.Rect(120, 705, 490, 735)).split())
        assert raw in p.get_textbox(pdf.Rect(120, 170, 490, 220))


def test_inline_row_is_rebuilt_only_from_unambiguous_source():
    from linguafloat.document_inline_publication import rows, write_row
    raw='Received July 15, 2019; Revised August 20, 2019; Editorial Decision August 21, 2019; Accepted August 30, 2019'
    with pdf.open() as doc, pdf.open() as out:
        p=doc.new_page(); p.insert_text((50,120),raw,fontsize=8)
        p.insert_text((50,160),'Methods: '+raw,fontsize=8)
        row,=rows(p); q=out.new_page(); q.insert_text((50,120),raw,fontsize=8)
        write_row(q,row); text=''.join(q.get_text().split())
        assert '录用：2019年8月30日' in text and text.count('2019')==4 and 'Received' not in text


def test_missing_qualifier_not_borrowed_from_second_comparator():
    from linguafloat.document_scientific import lost_elevated_comparison
    raw='Compared with the control, serum levels were significantly elevated, and showed an increase over group B.'
    assert lost_elevated_comparison(raw,'与对照组相比，血清指标，且显著高于 B 组。')
    assert not lost_elevated_comparison(raw,'与对照组相比，血清指标显著升高，且高于 B 组。')


def test_web_link_reanchors_only_the_unambiguous_printed_url():
    from linguafloat.document_link_anchors import restore
    with pdf.open() as a,pdf.open() as b:
        s=a.new_page(); t=b.new_page(); t.insert_text((50,130),'www.example.org/foo');s.insert_text((50,90),'www.example.org/foo');
        box=s.search_for('www.example.org/foo')[0];s.insert_link({'kind':pdf.LINK_URI,'from':box,'uri':'https://www.example.org/foo'});s=a.reload_page(s)
        assert restore(s,t)==1
        t=b.reload_page(t);assert t.get_links()[0]['from'].intersects(t.search_for('www.example.org/foo')[0]);assert restore(s,t)==0
