from unittest import TestCase

import pymupdf as fitz

from linguafloat.document_clip import _glyphs, _same_glyphs, show_source_region


class SourceRegionForms(TestCase):
    def test_outside_artwork_is_not_copied_but_crossing_artwork_is(self):
        with fitz.open() as art, fitz.open() as source, fitz.open() as dest:
            panel = art.new_page(width=100, height=100)
            panel.draw_circle((48, 45), 30, fill=(.8, .4, .1))
            panel.insert_text((30, 50), 'vector')
            page = source.new_page(width=400, height=250)
            page.show_pdf_page(fitz.Rect(280, 30, 380, 130), art, 0)
            page.insert_text((30, 65), 'body text')
            page.insert_text((30, 170), 'unrelated text')

            body = fitz.Rect(20, 50, 120, 76)
            edge = fitz.Rect(300, 65, 365, 100)
            for keep, expect_forms in [(body, 1), (edge, 3)]:
                target = dest.new_page(width=400, height=250)
                show_source_region(target, keep, source, 0)
                self.assertTrue(_same_glyphs(_glyphs(page, keep), _glyphs(target, target.rect)))
                self.assertEqual(page.get_pixmap(clip=keep).samples, target.get_pixmap(clip=keep).samples)
                # PyMuPDF inserts a clipped wrapper and a full-page Form.
                self.assertEqual(len(target.get_xobjects()), expect_forms + 1)

    def test_same_form_used_inside_and_outside_clip(self):
        with fitz.open() as art, fitz.open() as source, fitz.open() as dest:
            panel = art.new_page(width=100, height=100)
            panel.draw_rect(panel.rect + (2, 2, -2, -2), fill=(.3, .6, .8))
            panel.insert_text((20, 40), 'instance')
            page = source.new_page(width=400, height=250)
            keep = fitz.Rect(20, 20, 120, 120)
            page.show_pdf_page(keep, art, 0)
            contents = page.get_contents()[-1]
            source.update_stream(contents, b'q 220 0 0 220 re W n 1 0 0 1 160 0 cm ' +
                                 source.xref_stream(contents) + b' Q\n' + source.xref_stream(contents))
            page.insert_text((30, 170), 'unrelated text')
            target = dest.new_page(width=400, height=250)
            show_source_region(target, keep, source, 0)
            self.assertTrue(_same_glyphs(_glyphs(page, keep), _glyphs(target, target.rect)))
            self.assertEqual(page.get_pixmap(clip=keep).samples, target.get_pixmap(clip=keep).samples)
