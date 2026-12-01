from types import SimpleNamespace as NS
import unittest

from linguafloat.document_geometry import split_caption_groups


class CaptionEdges(unittest.TestCase):
    def test_identifier_split_then_trailing_connector_and_wrapped_alternative(self):
        def para(x, y, right, text, caption=False):
            return NS(box=NS(x=x, y=y, x2=right, y2=y+6), unicode=text,
                      layout_label='figure_caption' if caption else 'fallback_line',
                      pdf_style=NS(font_size=6), layout_id=9, xobj_id=0)
        lead=para(50,100,110,'Fig. 2. Structure of AB')
        middle=para(110.2,100,238,'C-1 and Z. X is either Q',True)
        tail=para(239,100,245,'or'); wrap=para(50,91,85,'X-linked W.')
        body=para(50,78,130,'A separate paragraph.')
        page=NS(pdf_paragraph=[lead,middle,tail,wrap,body]); words=[('ABC-1',(106,99,120,107)),('or',(239,99,245,107)),('X-linked',(50,90,74,98)),('W.',(77,90,85,98))]
        groups=split_caption_groups(page,words)
        self.assertEqual(len(groups),1)
        self.assertEqual({id(p) for p in groups[0][1]}, {id(p) for p in (lead,middle,tail,wrap)})
