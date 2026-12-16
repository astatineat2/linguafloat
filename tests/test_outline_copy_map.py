from linguafloat.document_outline_copy import corrected_cmap


BASE=b'1 begincodespacerange <22> <2f> endcodespacerange\n1 beginbfchar <2f> <002F> endbfchar\n1 beginbfrange <22> <23> <0022> endbfrange\nendcmap'


def test_outline_evidence_replaces_wrong_ascii_and_missing_control_but_keeps_neighbors():
    data=corrected_cmap(BASE,{1:'Δ',34:'↑'})
    assert b'<01> <0394>' in data and b'<22> <2191>' in data and b'<23> <0023>' in data and b'<2f> <002f>' in data
    assert corrected_cmap(data,{1:'Δ',34:'↑'}) is None


def test_no_overwrite_of_trusted_mapping_or_complex_encoded_ranges():
    assert corrected_cmap(BASE.replace(b'<002F>',b'<0394>'),{47:'↓'}) is None
    assert corrected_cmap(BASE.replace(b'<0022>',b'[<0022> <0023>]'),{1:'Δ'}) is None
    assert corrected_cmap(BASE+b' usecmap',{1:'Δ'}) is None
    assert corrected_cmap(BASE,{}) is None
