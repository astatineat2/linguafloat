from pathlib import Path
import unittest

import pymupdf as pdf

from linguafloat.document_source_fidelity import cropped_bibliography, operator_maps, apply_operator_maps, restore_columns


class SourceFidelity(unittest.TestCase):
    def test_missing_delta_copy_mapping_changes_only_verified_glyph(self):
        from linguafloat.document_source_fidelity import repair_delta_copy_maps
        path=next(Path('verification-feedback-20261129/percent-check-1d218187').rglob('*.双语.pdf'),None)
        if not path:self.skipTest('local regression material unavailable')
        with pdf.open(path) as old:
            page=old[5]; before=page.get_text(); pixels=page.get_pixmap().digest
            self.assertIn('\x05h',before); self.assertIn('\x05E',before)
            repair_delta_copy_maps(old)
            with pdf.open(stream=old.tobytes(),filetype='pdf') as new:
                self.assertEqual(new[5].get_pixmap().digest,pixels)
                self.assertEqual(new[5].get_text(),before.replace('\x05','Δ'))
                count=new.xref_length(); repair_delta_copy_maps(new);self.assertEqual(count,new.xref_length())

    def test_scientific_greek_copy_matches_painted_subset(self):
        path=next(Path('D:/翻译测试资料/生物').glob('06_Yin_*.pdf'),None)
        if not path:self.skipTest('local regression material unavailable')
        with pdf.open(path) as doc:
            pix=doc[6].get_pixmap().samples
            apply_operator_maps(doc,operator_maps(doc))
            with pdf.open(stream=doc.tobytes(),filetype='pdf') as result:
                text=''.join(result[6].get_text().split())
                for term in ('δ5.01','α-T-Araf','α-1,3-linked','β-T-linked'):
                    self.assertIn(term,text)
                self.assertEqual(pix,result[6].get_pixmap().samples)

    def test_cropped_two_column_citations(self):
        with pdf.open() as d:
            p=d.new_page(width=530,height=710)
            p.set_cropbox(pdf.Rect(8,4,520,705))
            p.insert_text((30,370),'REFERENCES',fontsize=10)
            for i in range(8):
                x,y=(30,390+i*13) if i<4 else (272,70+(i-4)*13)
                p.insert_text((x,y),f'{i+1}. Brown, A. (2010) Phys. Rev. 4, 15-17',fontsize=8)
            b=cropped_bibliography(p)
            self.assertEqual(len(b['boxes']),2)
            self.assertNotIn('REFERENCES',p.get_textbox(pdf.Rect(b['boxes'][1])))
            p.insert_text((272,101),'New subsection',fontsize=9)
            self.assertIsNone(cropped_bibliography(p))

    def test_normal_punctuation_is_not_a_symbol(self):
        with pdf.open() as d:
            d.new_page().insert_text((50,90),'0.1%, 0.01%')
            self.assertFalse(operator_maps(d))

    def test_larger_symbol_subset_keeps_each_verified_character(self):
        path=next(Path('D:/翻译测试资料/生物').glob('04_Yin_*.pdf'),None)
        if not path:self.skipTest('local regression material unavailable')
        with pdf.open(path) as doc:
            orig=doc[3].get_pixmap().samples
            apply_operator_maps(doc,operator_maps(doc))
            with pdf.open(stream=doc.tobytes(),filetype='pdf') as result:
                self.assertIn('α-linked',''.join(result[3].get_text().split()))
                self.assertIn('δH/δC',''.join(result[5].get_text().split()))
                self.assertEqual(orig,result[3].get_pixmap().samples)

    def test_missing_map_for_two_verified_inequalities(self):
        path=next(Path('D:/翻译测试资料/生物').glob('26_Deehan_*.pdf'),None)
        if not path:self.skipTest('local regression material unavailable')
        with pdf.open(path) as d:
            expected=[p.get_pixmap().samples for p in (d[18],d[20])]
            apply_operator_maps(d,operator_maps(d))
            with pdf.open(stream=d.tobytes(),filetype='pdf') as result:
                self.assertIn('≥8 drinks/week',''.join(result[18].get_text().splitlines()))
                self.assertIn('≤0.10%',result[20].get_text());self.assertIn('R1',result[20].get_text())
                self.assertEqual(expected,[result[i].get_pixmap().samples for i in (18,20)])

    def test_real_crop_restores_both_columns_without_overwriting_heading_above(self):
        path=next(Path('D:/翻译测试资料/生物').glob('28_Martens_*.pdf'),None)
        if not path:self.skipTest('local regression material unavailable')
        with pdf.open(path) as src,pdf.open() as target:
            page=src[-1];boundary=cropped_bibliography(page)
            self.assertIsNotNone(boundary)
            cols=[pdf.Rect(r) for r in boundary['boxes']]
            p=target.new_page(width=page.rect.width,height=page.rect.height)
            p.insert_text((370,41),'Running title')
            for r in cols:p.insert_text((r.x0+3,r.y0+12),'Broken citation')
            title=p.get_textbox(pdf.Rect(300,15,575,50));self.assertIn('Running title',title)
            restore_columns(p,page,cols)
            self.assertEqual(p.get_textbox(pdf.Rect(300,15,575,50)),title)
            self.assertNotIn('Broken citation',p.get_text())
            for r in cols:
                self.assertEqual(p.get_textbox(r).splitlines(),page.get_textbox(r).splitlines())
                self.assertEqual(p.get_pixmap(clip=r).samples,page.get_pixmap(clip=r).samples)

    def test_real_embedded_operator_changes_copy_not_pixels(self):
        path=next(Path('D:/翻译测试资料/生物').glob('38_HMP_*.pdf'),None)
        if not path:self.skipTest('local regression material unavailable')
        with pdf.open(path) as d:
            p=d[1]; orig=p.get_pixmap().samples
            self.assertIn(',0.01%',p.get_text())
            apply_operator_maps(d,operator_maps(d))
            # Reopen: font caches are per document.
            with pdf.open(stream=d.tobytes(),filetype='pdf') as changed:
                p=changed[1];text=p.get_text()
                for term in ('<0.01%','>0.1%','>0%','>1%','15%','61%'):self.assertIn(term,text)
                self.assertEqual(orig,p.get_pixmap().samples)

    def test_embedded_arithmetic_face_preserves_numbers_and_painted_symbols(self):
        path=next(Path('D:/翻译测试资料/生物').glob('38_HMP_*.pdf'),None)
        if not path:self.skipTest('local regression material unavailable')
        with pdf.open(path) as original:
            pixels=original[4].get_pixmap().digest
            self.assertIn('5 0.0052', original[4].get_text())
            apply_operator_maps(original, operator_maps(original))
            with pdf.open(stream=original.tobytes(), filetype='pdf') as changed:
                self.assertEqual(changed[4].get_pixmap().digest, pixels)
                self.assertIn('= 0.0052', changed[4].get_text())
                self.assertIn('= 0.0011', changed[4].get_text())
                self.assertIn('<0.01%', changed[1].get_text())
        with pdf.open() as doc:
            rendered = doc.new_page()
            rendered.insert_text((30, 40), '5 0.0052')
            self.assertFalse(operator_maps(doc))
