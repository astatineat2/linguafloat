import pytest

from linguafloat.document_references import _bibliographic_entry, _numbered_citation_evidence
from linguafloat.document_quantities import assess


def test_compact_authors_still_require_publication_metadata():
    assert _numbered_citation_evidence(['1. Hall J, Lee B. Thin films.', 'Mater Lett. 2021;5:312.',
                                        '2. Jun M-C, Park S-U. Oxide films. J Phys. 2022;9:12-18.'])
    assert not _bibliographic_entry('Hall J, Lee B. We deposited data at https://doi.org/10.1234/example.')


@pytest.mark.parametrize('first,second', [
    ('Wei\u00dfing C, et al. Title. Quaternary International. 2016; 411:327-345.',
     'El Carter A, White F. Title. Cell. 2012; 148:1258-1270. [PubMed: 22424233]'),
    ('Hunter,H.N., Desai,C. and Rizzo,A.B.2014. Title in 2013. Nucleic Acids Res., 42, D490-D495.',
     'Nelson,L. and Smith,Y. (2018) Title. Nucleic Acids Res., 46, D516-D521.'),
    ('Brown WF, Courtin CM, Van de Wiele T, Martins W, Smith JA. A wrapped author list. J. Biol. 2011;51(2):178-94.',
     'Hall J, Lee B. Title. Mater Lett. 2021;5:312.'),
    ('Lee H, Hill C. April 2011. Material separation device. JP patent 4675139B2.',
     'Fox R, Cole A. 2017. Localization. Microbiology (Reading) 163: 1420-1428.'),
])
def test_author_variants_require_two_independent_publication_suffixes(first, second):
    assert _numbered_citation_evidence(['1. '+first, '2. '+second])
    assert not _numbered_citation_evidence(['1. '+first, '2. El Carter A, White F. Download the dataset at https://doi.org/10.1234/example.'])
    assert not _bibliographic_entry('Lee H, Hill C. In April 2011, we examined US patent 4675139B2.')


@pytest.mark.parametrize('source,target,ok', [
    ('ratios approaching unity', '开关比接近 1', True), ('ratios approaching unity', '开关比接近 2', False),
    ('unity of the two groups', '两组的团结 1', False),
])
def test_unity_in_measurement_not_general_prose(source, target, ok):
    assert (not assess(source, target)[0]) == ok
