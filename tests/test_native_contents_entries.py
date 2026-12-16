from types import SimpleNamespace as NS
from linguafloat.document_contents import entries


def rows(numbers, wrap=False):
    words=[]
    for i,n in enumerate(numbers):
        y=100-20*i
        words.extend([(str(i+1)+'.',(5,y,9,y+6)),('Heading',(14,y,58,y+6))])
        if wrap and i==1:
            y-=9; words.append(('continued',(14,y,48,y+6)))
        words.append((str(n),(84,y,96,y+6)))
    return words


def test_wrap_and_repeated_target():
    box=NS(x=0,y=0,x2=100,y2=110)
    pages={n:'headingcontinued' for n in range(1,21)}
    assert [len(g) for g in entries(rows([12,12,15],True),box,pages)]==[1,2,1]


def test_numbered_body_measurements_are_not_page_targets():
    box=NS(x=0,y=0,x2=100,y2=110)
    pages={n:'unrelatedcontent' for n in range(1,21)}
    assert not entries(rows([12,5,15]),box,pages)
    assert not entries(rows([1990,1991,1992]),box,pages)
    assert not entries(rows([12,13,15]),box,pages)
