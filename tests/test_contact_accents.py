import sys
from pathlib import Path
import pymupdf as f
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from check_pdf_sample import compare


def test_mailto_alone_is_not_a_complete_field():
    from linguafloat.document_publisher_footer import restore_contact_labels
    with f.open() as src,f.open() as dst:
        a,b=src.new_page(),dst.new_page()
        for p in (a,b):
            if p is a:p.insert_text((42,75),'*Correspondence:',fontsize=9)
            p.insert_text((43+f.get_text_length('*Correspondence:',fontsize=9),75),'sample@example.org',fontsize=9)
            p.insert_link({'kind':f.LINK_URI,'from':p.search_for('sample@example.org')[0],'uri':'mailto:sample@example.org'})
        a,b=src.reload_page(a),dst.reload_page(b)
        assert 'missing-contact-label' in {r['rule'] for r in compare(a,b)}
        assert restore_contact_labels(a,b,'zh-Hans')==1
        assert restore_contact_labels(a,b,'zh-Hans')==0
        assert '通讯作者' in b.get_text() and len(b.get_links())==1
        assert not compare(a,b)


def test_real_currency_is_not_a_diacritic():
    from linguafloat.document_accents import source_words
    with f.open() as doc:
        p=doc.new_page();p.insert_font(fontname='Currency',fontbuffer=f.Font('helv').buffer)
        p.insert_text((40,70),'B€acker costs €12',fontname='Currency');assert '€12' in p.get_text()
        assert not source_words(p)


def test_contact_repair_leaves_occupied_space_and_other_languages_untouched():
    from linguafloat.document_publisher_footer import restore_contact_labels
    with f.open() as src,f.open() as dst:
        a,b=src.new_page(),dst.new_page();label='Corresponding author:';address='a@sample.org'
        a.insert_text((20,65),label+' '+address);anchor=a.search_for(address)[0]
        a.insert_link({'kind':f.LINK_URI,'from':anchor,'uri':'mailto:'+address});a=src.reload_page(a)
        b.insert_text((anchor.x0,65),address);assert restore_contact_labels(a,b,'en')==0
        b.insert_text((20,65),'Existing field');before=b.get_pixmap().samples
        assert restore_contact_labels(a,b,'zh-Hans')==0 and b.get_pixmap().samples==before


def test_frozen_author_and_citations_fail_old_pass_new():
    from linguafloat.document_accents import repair_typeset_words
    root=Path('D:/翻译测试资料/测试结果'); src=root/'20261123-生物首轮/22/direct'; old=root/'20261124-正文优先/冻结缺口定向复核/快照隔离终验/22'
    if not src.is_dir() or not old.is_dir():pytest.skip('local licensed sample not installed')
    with f.open(next(src.glob('*.pdf'))) as orig,f.open(next(old.rglob('*.译文.pdf'))) as doc:
        p=doc[0];assert 'B€ackhed' in p.get_text()
        assert 'misencoded-diacritic' in {r['rule'] for r in compare(orig[0],p)}
        assert repair_typeset_words(orig[0],p)==3
        with f.open(stream=doc.tobytes()) as saved:
            q=saved[0];assert len(q.search_for('Bäckhed'))==3 and '€' not in q.get_text()
            assert repair_typeset_words(orig[0],q)==0
