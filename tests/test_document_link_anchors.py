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
