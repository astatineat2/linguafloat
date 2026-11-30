"""Local, comparison-only evidence for the searchable PDF translation paths."""
import re
from collections import Counter
from datetime import date
from decimal import Decimal

from linguafloat.document_context import normalize_numeric_ranges, separate_dotted_cross_references

STYLE = r'''(?:<style\s+id\s*=\s*(?:'\d+'|"\d+")\s*>|</style\s*>)'''
STYLE_TAG = re.compile(STYLE)
SLOT = re.compile(r'\{[vV]\d+\}')
MAGNITUDE = r'[-+−]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][-+−]?\d+)?'
NUMBER = re.compile(f'({MAGNITUDE})(\\s*[%％])?')
DECIMAL_COMMA = re.compile(r'(?<![\w.,])([0-9]+),([0-9]+)(?![\d.,])', re.ASCII)
GROUPS = re.compile(r'(?<![\w.,])\d{1,3}(?:,\d{3})+(?![\d,])', re.ASCII)
COUNT_NOUN = re.compile(r'\s+(?:samples?|patients?|participants?|cases?|cells?|trials?|records?)\b', re.I)
MONTHS = 'January February March April May June July August September October November December'.split()
MONTH_NAMES = '|'.join(MONTHS)
FULL_DATE = re.compile(
    rf'(?<![A-Za-z0-9_.])(?P<day_first>[0-9]{{1,2}})\s+(?P<month_after>{MONTH_NAMES})\s+(?P<year_after>[0-9]{{4}})(?![A-Za-z0-9_]|\.\d)'
    rf'|(?<![A-Za-z0-9_])(?P<month_first>{MONTH_NAMES})\s+(?P<day_after>[0-9]{{1,2}})(?:\s*[,\uff0c]\s*|\s+)(?P<year_last>[0-9]{{4}})(?![A-Za-z0-9_]|\.\d)'
    r'|(?<!\d)(?P<year_zh>\d{4})\s*\u5e74\s*(?P<month_zh>\d{1,2})\s*\u6708\s*(?P<day_zh>\d{1,2})\s*\u65e5', re.I)
MONTH_DAY = re.compile(r'\b('+MONTH_NAMES+r')\s+(\d{1,2})\b(?!\.\d)',re.I)
DIGITS = '零一二三四五六七八九'
SUPERSCRIPTS = str.maketrans('⁺⁻⁰¹²³⁴⁵⁶⁷⁸⁹','+-0123456789')


def _calendar_date(match):
    if match['year_zh']:
        y, m, d = map(int, (match['year_zh'], match['month_zh'], match['day_zh']))
    else:
        y = int(match['year_after'] or match['year_last'])
        m = MONTHS.index((match['month_after'] or match['month_first']).title()) + 1
        d = int(match['day_first'] or match['day_after'])
    try:
        return date(y, m, d)
    except ValueError:
        return None


def plain(text, dates=None):
    text = SLOT.sub(' | ', STYLE_TAG.sub('', text))
    def normalize_date(match):
        value = _calendar_date(match)
        if value is None:
            return match[0]
        if dates is None:
            return f' {value.year:04d}{value.month:02d}{value.day:02d} '
        dates[value] += 1
        return ' | '

    text = FULL_DATE.sub(normalize_date, text)
    text = re.sub(r'\b((?:ratios?|values?|coefficients?)\s+(?:approach(?:es|ing|ed)?|near|close to|equal to)\s+)unity\b',
                  r'\g<1>1', text, flags=re.I)
    text = re.sub(r'\bNo\.(?=\d)', 'No. ',text,flags=re.I)
    text = MONTH_DAY.sub(lambda m:f' {MONTHS.index(m[1].title())+1}月{m[2]}日',text)
    text = re.sub(r'(?<!\d)(\d{2})\s*世纪\s*(\d0)\s*年代',lambda m:str((int(m[1])-1)*100+int(m[2]))+'s',text)
    text = re.sub(r'\b(\d+)\s+decades?\b',lambda m:str(int(m[1])*10)+' years',text,flags=re.I)
    text = re.sub(r'\$(\d+(?:\.\d+)?)\s+billion\b',lambda m:str(Decimal(m[1])*10)+'亿美元',text,flags=re.I)
    text = re.sub(r'(\d+(?:\.\d+)?)\s*×\s*10([⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)',
                  lambda m:m[1]+'e'+m[2].translate(SUPERSCRIPTS), text)
    text = re.sub(r'(?<=[A-Za-z㐀-鿿])-(?=\d+\s*[-‐‑]\s*[A-Za-z㐀-鿿])', ' ', text)
    text = GROUPS.sub(lambda m: m[0].replace(',', '') if m[0].count(',') > 1 or
                      COUNT_NOUN.match(text,m.end()) else m[0], text)
    return normalize_numeric_ranges(separate_dotted_cross_references(text))


def key(m):
    return Decimal(m[1].replace('−','-')), bool(m[2])


def numbers(text):
    return Counter(map(key, NUMBER.finditer(plain(text))))


UNIT_GROUPS = ('nm 纳米', 'mm 毫米', 'μm µm um 微米', 'cm 厘米', 'km 千米 公里',
               'mg 毫克', 'μg µg ug 微克', 'kg 千克 公斤', 'mL ml 毫升', 'μL µL uL 微升',
               'mW 毫瓦', 'MW 兆瓦', 'kW 千瓦', 'MPa 兆帕', 'kPa 千帕', 'Pa 帕斯卡',
               'ms 毫秒', 'nmol 纳摩尔', 'mM 毫摩尔每升', 'mV 毫伏', 'kV 千伏', 'g 克', 's 秒')
UNITS = {name:g.split()[0] for g in UNIT_GROUPS for name in g.split()}
UNIT = re.compile(r'\s*('+'|'.join(map(re.escape,sorted(UNITS,key=len,reverse=True)))+r')(?![a-zA-Z])')
JOIN = re.compile(r'\s*(?:,|、|，|–|至|和|与|及|and|or|to|versus|或|对比)\s*',re.I)
OPS = {'不小于':'≥','大于等于':'≥','不大于':'≤','小于等于':'≤','小于':'<','大于':'>',
       '<=':'≤','>=':'≥','<':'<','>':'>','≥':'≥','≤':'≤'}
OP = '|'.join(map(re.escape,sorted(OPS,key=len,reverse=True)))
REL = re.compile(r'(?<![a-zA-Z0-9_])([a-zA-Z])\s*('+OP+r')\s*$')
INVERSE = {'>':'<','<':'>','≥':'≤','≤':'≥'}
REVERSE_REL = re.compile(r'\s*('+OP+r')\s*([a-zA-Z])(?![a-zA-Z0-9_])')
LABEL = re.compile(r'(?<![a-zA-Z0-9_])([A-Za-z])\s*(?:[:：=]|为|為)\s*$')
IDENTIFIER = re.compile(r'(?<![a-zA-Z0-9_])[A-Z]{2,}[0-9]+[A-Za-z0-9]*(?![a-zA-Z0-9_])')

MEASUREMENT = re.compile(r'(?<![\w.,])(\d+)([.,])(\d+)(?![\d.,])', re.ASCII)
LOWER = re.compile(r'(?<![\w.])(\d+)\s+times\s+lower\b', re.I)
FRACTION = re.compile(r'(?:降(?:低)?[至到]|减(?:少)?[至到]|为|是)\s*(?:原来|原先|原值|原数值|参考值)?的?\s*(?:([一二三四五六七八九]|\d+)分之一|1\s*[/／]\s*(\d+))')
ORDER = re.compile(r'(?<![A-Za-z0-9])([A-Z])\s*组?\s*(?:、|，|和|与|及|先后|后)\s*([A-Z])(?![A-Za-z0-9])')
_VALUE = rf'({MAGNITUDE}(?:\s*[%％])?)'
RESPECTIVE = re.compile(r'(?:两组|二组|两者|组)?\s*分别(?:为|是|占)?\s*'+_VALUE+r'\s*(?:和|与|及|、|，)\s*'+_VALUE+r'(?![\d.])')


def source_notation(source, *cells):
    """Only a source measurement supplies locale evidence; never use target magnitudes."""
    cues = set()
    for text in (source,*cells):
        for m in MEASUREMENT.finditer(text):
            if UNIT.match(text,m.end()) and (len(m[3]) != 3 or m[1]=='0'):
                cues.add(m[2])
    return cues.pop() if len(cues)==1 else None


def resolve_measurements(text, notation):
    def convert(m):
        if m[2] != ',' or not UNIT.match(text,m.end()): return m[0]
        if len(m[3]) != 3 or m[1]=='0' or notation==',': return m[1]+'.'+m[3]
        if notation=='.': return m[1]+m[3]
        return m[0]
    return MEASUREMENT.sub(convert,text)


def bind_respectively(source_labels, target, labels):
    order=list(dict.fromkeys(label for label,_ in source_labels))
    pairs=list(RESPECTIVE.finditer(target))
    if labels or len(order)!=2 or sum(source_labels.values())!=2 or len(pairs)!=1: return labels
    pair=pairs[0]; prefix=target[:pair.start()]
    named=list(ORDER.finditer(prefix))
    if named:
        order=list(named[-1].groups())
    return Counter((label,key(NUMBER.fullmatch(val.strip()))) for label,val in zip(order,pair.groups()))


def evidence(text):
    units, relations, labels = Counter(), Counter(), Counter()
    previous = []
    last_end = None
    for m in NUMBER.finditer(text):
        n = key(m)
        if last_end is None or not JOIN.fullmatch(text[last_end:m.start()]):
            previous = []
        previous.append(n)
        last_end = m.end()
        unit = UNIT.match(text,m.end())
        if unit:
            name = UNITS[unit[1]]
            slash = re.match(r'\s*[/／]\s*',text[unit.end():])
            if slash and (den := UNIT.match(text,unit.end()+slash.end())):
                name += '/'+UNITS[den[1]]
            units.update((v,name) for v in previous)
            previous = []
        rel = REL.search(text,0,m.start())
        if rel:
            relations[rel[1],OPS[rel[2]],n] += 1
        rev = REVERSE_REL.match(text,m.end())
        if rev:
            relations[rev[2],INVERSE[OPS[rev[1]]],n] += 1
        label = LABEL.search(text,0,m.start())
        if label:
            labels[label[1],n] += 1
    return units,relations,labels


def assess(source, target):
    """Return (proven mismatch, unresolved evidence). Neither rewrites output."""
    if not any(c.isdigit() for c in source+target):
        return '', ''
    source_dates, target_dates = Counter(), Counter()
    a, b = plain(source, source_dates), plain(target, target_dates)
    if source_dates != target_dates:
        return '\u65e5\u671f\u7684\u5e74\u3001\u6708\u3001\u65e5\u6216\u51fa\u73b0\u6b21\u6570\u53d1\u751f\u53d8\u5316', ''
    notation=source_notation(a)
    a,b = (resolve_measurements(t,notation) for t in (a,b))
    review = ('逗号数值的含义待核验' if Counter(DECIMAL_COMMA.findall(a)) !=
              Counter(DECIMAL_COMMA.findall(b)) else '')
    folds=Counter(int(m[1]) for m in LOWER.finditer(a))
    fractions=list(FRACTION.finditer(b))
    if folds and fractions:
        def denominator(m):
            s=m[1] or m[2]; return int(s) if s.isdecimal() else DIGITS.index(s)
        values=Counter(denominator(m) for m in fractions)
        neg_source=bool(re.search(r'\b(?:not|no)\s+\d+\s+times\s+lower',a,re.I))
        neg_target=bool(re.search(r'(?:未|没有|并非|并未)\s*(?:降低?|减少?)[至到]',b))
        if values==folds and neg_source==neg_target and len(fractions)==1:
            b=FRACTION.sub(lambda m:str(denominator(m)),b)
        elif len(folds)==len(values)==1 and sum(folds.values())==sum(values.values())==1:
            return '倍数的方向或分母发生变化',''
        else: review='倍数与分数的含义待核验'
    elif (fractions and re.search(r'\b\d+\s+times\s+higher\b',a,re.I) and re.search(r'降(?:低)?[至到]',b)
          or folds and re.search(r'(?:提高|增加|升高|升至|升到)(?:了|至|到)?(?:原来的)?\s*[一二三四五六七八九\d]+(?:倍|分之一)',b)
          and not re.search(r'\b(?:higher|increase\w*)\b',a,re.I)):
        return '倍数的方向发生变化',''
    ida,idb = (Counter(IDENTIFIER.findall(STYLE_TAG.sub(' ',SLOT.sub(' ',t)))) for t in (source,target))
    if ida != idb:
        if ida-idb and idb-ida:
            return '科学标识与数值对应关系发生变化',''
        review='科学标识的对应关系待核验'
    # A Chinese classifier sometimes spells out a count written as digits in
    # the source. Consume only unmatched counts; unrelated words like 一项
    # must not introduce a measurement into an otherwise matching pair.
    need = Counter(map(key,NUMBER.finditer(a))) - Counter(map(key,NUMBER.finditer(b)))
    if need:
        def word(m):
            nonlocal review
            n = DIGITS.index(m[1]); k=(Decimal(n),False)
            if need[k]:
                need[k]-=1
                if m[0].endswith('分之一'):
                    review = '倍数与分数的含义待核验'
                    return str(n)+'分之一'
                return str(n)
            return m[0]
        b = re.sub(r'(?<![零一二两三四五六七八九十百千])([一二三四五六七八九])(?:分之一|(?=状态|狀態|[种项类个态组]))',word,b)
    if Counter(map(key,NUMBER.finditer(a))) != Counter(map(key,NUMBER.finditer(b))):
        # Try both interpretations for a *specific* comma token, never erase all
        # commas. Even a plausible decimal conversion is not proof of locale.
        def ambiguous(text, other):
            def resolve(m):
                nonlocal review
                for v in [m[1]+'.'+m[2]] + ([m[1]+m[2]] if len(m[2])==3 else []):
                    if any(key(n)[0]==Decimal(v) for n in NUMBER.finditer(other)):
                        review='逗号数值的分组或小数含义待核验：'+m[0]
                        return v
                return m[0]
            return DECIMAL_COMMA.sub(resolve,text)
        a,b = ambiguous(a,b), ambiguous(b,a)
        if Counter(map(key,NUMBER.finditer(a))) != Counter(map(key,NUMBER.finditer(b))):
            return '片段正文数值发生变化',''
    lefts=evidence(a); u,r,l=evidence(b)
    for left,right,reason in zip(lefts,(u,r,bind_respectively(lefts[2],b,l)),('单位','比较方向或界限','对象与数值对应关系')):
        if left == right:
            continue
        if left-right and right-left:
            return reason+'发生变化',''
        review = review or reason+'的对应关系待核验'
    return '',review
