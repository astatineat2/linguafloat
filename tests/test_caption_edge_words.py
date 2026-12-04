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

    def test_native_caption_frame_can_recover_a_whole_word_prefix_on_second_line(self):
        def box(x, y, right, top):
            return NS(x=x, y=y, x2=right, y2=top)

        def para(text, bounds, caption=False):
            return NS(box=box(*bounds), unicode=text, layout_label='figure_caption' if caption else 'fallback_line',
                      pdf_style=NS(font_size=8), layout_id=5, xobj_id=0)

        prefix = para('Fig. 3 growth sub', (50, 90, 110, 98))
        first = para('strate grown', (110.2, 90, 230, 98), True)
        wrap = para('Material A changed', (50, 80, 120, 88))
        second = para('the results', (123, 80, 192, 88), True)
        neighbor = para('A separate caption', (240, 80, 325, 88))
        page = NS(pdf_paragraph=[prefix, first, wrap, second, neighbor])
        words = [('substrate', (104, 89, 128, 99)), ('Material', (50, 79, 75, 89)),
                 ('A', (78, 79, 84, 89)), ('changed', (87, 79, 120, 89))]
        regions = [('caption', box(50, 79, 230, 99), [])]
        group = split_caption_groups(page, words, regions)[0][1]
        self.assertEqual(set(map(id, group)), set(map(id, (prefix, first, wrap, second))))
        self.assertNotIn(wrap, split_caption_groups(page, words, [])[0][1])
        wrap.unicode = 'Fig. 4 Material A changed'
        self.assertNotIn(wrap, split_caption_groups(page, words, regions)[0][1])

    def test_old_snapshot_with_orphan_inside_a_multirow_caption_is_not_replayed(self):
        from linguafloat.document_geometry import stale_split_caption
        frame = NS(x=50,y=80,x2=460,y2=99)
        caption = NS(box=frame,layout_label='figure_caption',xobj_id=0,unicode='图 3 说明',pdf_style=NS(font_size=8))
        orphan = NS(box=NS(x=50,y=80,x2=130,y2=88),layout_label='fallback_line',xobj_id=0,unicode='另一部分')
        page = NS(pdf_paragraph=[caption,orphan])
        regions = [('caption',frame,[])]
        self.assertTrue(stale_split_caption(page, regions))
        orphan.box.x, orphan.box.x2 = 470, 550
        self.assertFalse(stale_split_caption(page, regions))
        self.assertFalse(stale_split_caption(page, []))
