import pymupdf as pdf

from linguafloat.document_link_anchors import restore


def test_restore_same_uri_at_two_proved_positions_but_not_at_changed_text():
    uri = 'https://example.org/detail'
    with pdf.open() as source, pdf.open() as target:
        original = source.new_page()
        rendered = target.new_page()
        literal = 'Publication details'
        for y in (100, 140, 180):
            original.insert_text((40, y), literal)
            rendered.insert_text((40, y), literal if y != 180 else 'Unrelated link text')
        areas = original.search_for(literal)
        for area in areas:
            original.insert_link({'kind': pdf.LINK_URI, 'uri': uri, 'from': area})
        rendered.insert_link({'kind': pdf.LINK_URI, 'uri': uri, 'from': areas[0]})
        assert restore(source.reload_page(original), target.reload_page(rendered)) == 1
        links = target[0].get_links()
        assert len(links) == 2 and all(link['uri'] == uri for link in links)
        assert sorted(round(link['from'].y0) for link in links) == [round(r.y0) for r in areas[:2]]


def _restore_wrapped(literal, uri, lines):
    """原稿一行写完的链接，译文里按 lines 分行排放；返回补上的链接文字。"""
    with pdf.open() as source, pdf.open() as target:
        original, rendered = source.new_page(), target.new_page()
        original.insert_text((60, 100), literal)
        original.insert_link({'kind': pdf.LINK_URI, 'uri': uri, 'from': original.search_for(literal)[0]})
        for x, y, text in lines:
            rendered.insert_text((x, y), text, fontname='china-s')
        restore(source.reload_page(original), target.reload_page(rendered))
        with pdf.open('pdf', target.tobytes()) as saved:
            page = saved[0]
            areas = sorted((link['from'] for link in page.get_links() if link['uri'] == uri), key=lambda r: r.y0)
            return [page.get_textbox(r + (1, 3, -1, -3)).strip() for r in areas]


def test_换行拆开的图号和网址仍能补上链接():
    figure = 'https://example.org/supplementary-data'
    assert _restore_wrapped('Fig. S1', figure, [(40, 110, '筛选过程见图'), (40, 125, 'S1。接下来')]) == ['图', 'S1']
    code = 'https://github.com/someone/project'
    assert _restore_wrapped(code, code, [(40, 110, '链接为 https://github.'), (40, 125, 'com/someone/project ，提交')]) == [
        'https://github.', 'com/someone/project']


def test_换行处文字不等于锚文字或有两处时不补链接():
    figure = 'https://example.org/supplementary-data'
    assert _restore_wrapped('Fig. S1', figure, [(40, 110, '筛选过程见图'), (40, 125, 'S10。接下来')]) == []
    assert _restore_wrapped('Fig. S1', figure, [(40, 110, '筛选过程见图'), (40, 125, 'S1。接下来'),
                                               (40, 160, '另外也见图'), (40, 175, 'S1。最后')]) == []


def test_没有换行的图号仍只补一处():
    figure = 'https://example.org/supplementary-data'
    assert _restore_wrapped('Fig. S1', figure, [(40, 110, '筛选过程见图S1。接下来')]) == ['图S1']


def test_左栏越过页面正中线时仍在本栏内找链接():
    uri = 'https://example.org/supplementary-data'
    with pdf.open() as source, pdf.open() as target:
        original, rendered = source.new_page(width=595, height=780), target.new_page(width=595, height=780)
        # 左栏从 155 起、越过正中线 297.5；链接在左栏行尾，译文里移到了行首。
        for n, text in enumerate(('the model effectively converges as it is now', 'in the pre-training loss history of Fig. S3')):
            original.insert_text((155, 300+18*n), text, fontsize=9.8)
        area = original.search_for('Fig. S3')[0]
        assert (area.x0+area.x1)/2 > original.rect.width/2+5
        original.insert_link({'kind': pdf.LINK_URI, 'uri': uri, 'from': area})
        rendered.insert_text((160, 250), '图S3所示', fontname='china-s', fontsize=10)
        assert restore(source.reload_page(original), target.reload_page(rendered)) == 1
        assert target[0].get_links()[0]['from'].x0 < 200
