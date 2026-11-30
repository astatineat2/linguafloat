import pytest

from linguafloat.document_references import _bibliographic_entry, _numbered_citation_evidence
from linguafloat.document_quantities import assess


def test_compact_authors_still_require_publication_metadata():
    assert _numbered_citation_evidence(['1. Hall J, Lee B. Thin films.', 'Mater Lett. 2021;5:312.',
                                        '2. Jun M-C, Park S-U. Oxide films. J Phys. 2022;9:12-18.'])
    assert not _bibliographic_entry('Hall J, Lee B. We deposited data at https://doi.org/10.1234/example.')


@pytest.mark.parametrize('source,target,ok', [
    ('ratios approaching unity', '开关比接近 1', True), ('ratios approaching unity', '开关比接近 2', False),
    ('unity of the two groups', '两组的团结 1', False),
])
def test_unity_in_measurement_not_general_prose(source, target, ok):
    assert (not assess(source, target)[0]) == ok
