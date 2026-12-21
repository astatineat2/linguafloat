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
MONTH_NUMBER = {name.lower(): number for number, month in enumerate(MONTHS, 1)
                for name in (month, month[:3])}
MONTH_NUMBER['sept'] = 9
MONTH_NAMES = '|'.join(sorted(MONTH_NUMBER, key=len, reverse=True))
MONTH = rf'(?:{MONTH_NAMES})\.?'
DAY = r'[0-9]{1,2}'
ORDINAL = r'(?:st|nd|rd|th)?'
YEAR = (
    r'(?:(?:19|20)[0-9]{2}(?-i:(?![a-z0-9_]|[A-Z](?![a-z])|[.,]\d))'
    r'|(?:19|20)[0-9]{2}(?=\d{4}-\d{3}[\dX])'
    r'|[0-9]{4}(?![A-Za-z0-9_]|[.,]\d))'
)
DATE = re.compile(
    rf'(?<![A-Za-z0-9_.])(?P<day_first>{DAY})(?:(?:st|nd|rd|th)\s*|\s+|(?-i:(?=[A-Z])))(?P<month_after>{MONTH})\s*(?P<year_after>{YEAR})'
    rf'|(?<![A-Za-z0-9_])(?P<month_first>{MONTH})\s*(?P<day_after>{DAY}){ORDINAL}(?:\s*[,\uff0c]\s*|\s+)(?P<year_last>{YEAR})'
    rf'|(?<![A-Za-z0-9_])(?P<month_only>{MONTH})(?:\s*[,\uff0c]\s*|\s+)(?P<year_only>{YEAR})'
    r'|(?<!\d)(?P<year_zh>\d{4})\s*\u5e74\s*(?P<month_zh>\d{1,2})\s*\u6708'
    r'(?:\s*(?P<day_zh>\d{1,2})\s*[\u65e5\u53f7])?'
    r'|(?<!\d)(?P<year_iso>(?:19|20)\d{2})[-/](?P<month_iso>0?[1-9]|1[0-2])[-/](?P<day_iso>0?[1-9]|[12]\d|3[01])(?!\d)', re.I)
MONTH_DAY = re.compile(rf'\b({MONTH})\s+({DAY})\b(?![.,]\d|\s+\d)', re.I)
DAY_MONTH = re.compile(rf'(?<![A-Za-z0-9_.])({DAY}){ORDINAL}\s+({MONTH})(?!\s+[0-9]{{4}}|[A-Za-z0-9_])', re.I)
TITLE_MONTH = '|'.join(name.title() for name in sorted(MONTH_NUMBER, key=len, reverse=True))
JOINED_DATE = re.compile(
    rf'(?i:\b(?:as\s+of|up\s+to|prior\s+to|starting\s+on|week\s+ending|received|revised|accepted|published|available\s+online):?)'
    rf'(?=(?:{TITLE_MONTH})\.?\s+(?:{YEAR}|{DAY}{ORDINAL},?\s+{YEAR})|(?i:{DAY}{ORDINAL}\s+{MONTH}\s+{YEAR}))')
MONTH_RANGE_EN = re.compile(
    rf'(?<![A-Za-z0-9_])(?P<m1>{MONTH})(?:\s*[-–—−~]\s*|\s+(?:to|through)\s+)(?P<m2>{MONTH})'
    rf'(?:(?:\s*[,\uff0c]\s*|\s+)(?P<year>{YEAR}))?(?![A-Za-z0-9_])', re.I)
MONTH_RANGE_ZH = re.compile(
    r'(?:(?<!\d)(?P<year>\d{4})\s*\u5e74\s*)?'
    r'(?<!随访)(?<!观察)(?<!治疗)(?<!持续)(?<!间隔)(?<!历时)(?<!为期)(?<!经过)(?<!约)(?<!近)(?<!共)(?<!达)(?<!每)'
    r'(?P<m1>\d{1,2})\s*(?:\u6708\u4efd?)?\s*(?:[-–—−~至到]\s*)(?P<m2>\d{1,2})\s*\u6708\u4efd?'
    r'(?!龄|内|以上|以下|左右|之后|之前|后|前|以来|期间|时)')
_DIM_LOWER_NOUN = r'(?=\s+(?:model|lattice|sheet|material|system|space|printing|structure|crystal|mapping|array|network|film|grid|gas|chain|plane|surface)s?\b)'
DIM_EN = re.compile(
    r'(?<![A-Za-z0-9.])(?:([1234])[-‐‑]?D|(1|2|3|4|(?i:one|two|three|four))[-‐‑\s]+(?i:dimensional\w*)|([1234])d' + _DIM_LOWER_NOUN + r')(?![A-Za-z0-9])'
)
_DIM_FIG_PREFIX = re.compile(
    r'(?:fig(?:ure)?s?\.?|panels?|tables?|extended\s+data\s+figs?\.?|图|表|附图|插图|子图|扩展数据图)'
    r'(?:\s*\d+[a-zA-Z]?\s*(?:[,，、]|[-–—~]|and|to|和|与|至)\s*)*\s*$',
    re.I,
)
DIM_ZH = re.compile(r'(?<![零一二两三四五六七八九十百千第统])([一二三四])维')
_DIM_MAP = {'1': 'ONE', '2': 'TWO', '3': 'THREE', '4': 'FOUR',
            '一': 'ONE', '二': 'TWO', '三': 'THREE', '四': 'FOUR',
            'one': 'ONE', 'two': 'TWO', 'three': 'THREE', 'four': 'FOUR'}
DIGITS = '零一二三四五六七八九'
SUPERSCRIPTS = str.maketrans('⁺⁻⁰¹²³⁴⁵⁶⁷⁸⁹','+-0123456789')
SUBSCRIPTS = str.maketrans('₀₁₂₃₄₅₆₇₈₉','0123456789')


def _calendar_date(match, text):
    if match['year_zh']:
        y, m = map(int, (match['year_zh'], match['month_zh']))
        d = int(match['day_zh']) if match['day_zh'] else None
    elif match['year_iso']:
        y, m, d = map(int, (match['year_iso'], match['month_iso'], match['day_iso']))
    else:
        name = match['month_after'] or match['month_first'] or match['month_only']
        if match['month_only'] and (
                name.rstrip('.') in {'may', 'MAY'}
                or COUNT_NOUN.match(text, match.end()) or UNIT.match(text, match.end())):
            return None
        y = int(match['year_after'] or match['year_last'] or match['year_only'])
        m = MONTH_NUMBER[name.rstrip('.').lower()]
        day = match['day_first'] or match['day_after']
        d = int(day) if day else None
    try:
        date(y, m, d if d is not None else 1)
        return y, m, d
    except ValueError:
        return None


def plain(text, dates=None):
    text = SLOT.sub(' | ', STYLE_TAG.sub('', text))
    text = JOINED_DATE.sub(lambda match: match[0] + ' ', text)

    def normalize_month_range_en(match):
        m1 = MONTH_NUMBER[match['m1'].rstrip('.').lower()]
        m2 = MONTH_NUMBER[match['m2'].rstrip('.').lower()]
        year = int(match['year']) if match['year'] else None
        if dates is not None:
            dates[('range', year, m1, m2)] += 1
            return ' | '
        return f" {year} " if year else " "

    def normalize_month_range_zh(match):
        m1, m2 = int(match['m1']), int(match['m2'])
        if not (1 <= m1 <= 12 and 1 <= m2 <= 12):
            return match[0]
        year = int(match['year']) if match['year'] else None
        if dates is not None:
            dates[('range', year, m1, m2)] += 1
            return ' | '
        return f" {year} " if year else " "

    text = MONTH_RANGE_EN.sub(normalize_month_range_en, text)
    text = MONTH_RANGE_ZH.sub(normalize_month_range_zh, text)
    def normalize_dim_en(match):
        short_num = match[1] or match[3]
        if short_num and _DIM_FIG_PREFIX.search(text[:match.start()]):
            return match[0]
        return f' __DIM_{_DIM_MAP[(short_num or match[2]).lower()]}__ '

    text = DIM_EN.sub(normalize_dim_en, text)
    text = DIM_ZH.sub(lambda m: f' __DIM_{_DIM_MAP[m[1]]}__ ', text)
    def normalize_date(match):
        value = _calendar_date(match, text)
        if value is None:
            return match[0]
        if dates is None:
            year, month, day = value
            return f' {year:04d}{month:02d}' + (f'{day:02d} ' if day is not None else ' ')
        dates[value] += 1
        return ' | '

    text = DATE.sub(normalize_date, text)
    text = re.sub(r'\b((?:ratios?|values?|coefficients?)\s+(?:approach(?:es|ing|ed)?|near|close to|equal to)\s+)unity\b',
                  r'\g<1>1', text, flags=re.I)
    text = re.sub(r'\b(?:No|Vol|pp?|Figs?|Eqs?|Tabs?|Refs?)\.(?=\d)', r'\g<0> ', text, flags=re.I)
    def normalize_month_day(m):
        day = int(m[2])
        if not 1 <= day <= 31 or m[1] == 'may' or COUNT_NOUN.match(text, m.end()) or UNIT.match(text, m.end()):
            return m[0]
        return f" {MONTH_NUMBER[m[1].rstrip('.').lower()]}月{day}日"

    def normalize_day_month(m):
        day = int(m[1])
        if not 1 <= day <= 31 or m[2] == 'may' or COUNT_NOUN.match(text, m.end()) or UNIT.match(text, m.end()):
            return m[0]
        return f" {MONTH_NUMBER[m[2].rstrip('.').lower()]}月{day}日"

    text = MONTH_DAY.sub(normalize_month_day, text)
    text = DAY_MONTH.sub(normalize_day_month, text)
    text = re.sub(r'(?<!\d)(\d{2})\s*世纪\s*(\d0)\s*年代',lambda m:str((int(m[1])-1)*100+int(m[2]))+'s',text)
    text = re.sub(r'\b(\d+)\s+decades?\b',lambda m:str(int(m[1])*10)+' years',text,flags=re.I)
    text = re.sub(r'\$(\d+(?:\.\d+)?)\s+billion\b',lambda m:str(Decimal(m[1])*10)+'亿美元',text,flags=re.I)
    text = re.sub(r'(\d+(?:\.\d+)?)\s*×\s*10([⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)',
                  lambda m:m[1]+'e'+m[2].translate(SUPERSCRIPTS), text)
    text = text.translate(SUBSCRIPTS)
    text = text.replace('\xad', '')
    text = re.sub(r'(?<=[A-Za-z㐀-鿿])-(?=\d+\s*[-‐‑]\s*[A-Za-z㐀-鿿])', ' ', text)
    # Normalize non-mathematical identifier hyphens (e.g. Galectin-1, IL-6, 半乳糖凝集素-1)
    # without touching real negative measurements like "气温-20°C", "读数-5度", "为-5.2", or "x-1".
    # The (?!\d) guard prevents \d+ from backtracking past a protected unit suffix.
    text = re.sub(r'(?<=[A-Za-z]{2})[-‐‑](?=\d+(?!\d|[.,]\d|\s*(?:°C|℃|K\b|%|％|mV|V\b|mm|cm|nm|μm|µm|um|mg|kg)))', ' ', text)
    text = re.sub(r'(?<![A-Za-z0-9_])([CHONSPF])[-‐‑](?=\d+(?!\d|[.,]\d|\s*(?:°C|℃|K\b|%|％|mV|V\b|mm|cm|nm|μm|µm|um|mg|kg)))', r'\1 ', text)
    text = re.sub(r'(?<=[\u3400-\u9fff])(?<![在为至到达约从于呈有较比减增差值度率低高降升温移数位得分])[-‐‑](?=\d+(?!\d|[.,]\d|\s*(?:°C|℃|K\b|%|％|mV|V\b|kJ|kcal|度|米|克|秒|个|mm|cm|nm|μm|µm|um|mg|kg)))', ' ', text)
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
        missing, introduced = ida-idb, idb-ida
        # A PDF can join a model and a prose word. Require an unchanged base
        # identifier and independent evidence of that entire trailing word.
        for identifier, count in list(missing.items()):
            joined = re.fullmatch(r'([A-Z]{2,}[0-9]+)([a-z]{3,})', identifier)
            if (joined and introduced[joined[1]] == count
                    and re.search(r'\b'+re.escape(joined[2])+r'\b', source)):
                del missing[identifier]
                del introduced[joined[1]]
        if missing and introduced:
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
    # Match spelled-out mathematical "one"/"unity" or "zero" in English source
    # ONLY when the translation actually wrote the corresponding digit 1 or 0
    # (so both "简化为 1" and "简化为一", "0 浓度" and "零浓度" pass cleanly).
    extra = Counter(map(key,NUMBER.finditer(b))) - Counter(map(key,NUMBER.finditer(a)))
    if extra[(Decimal(1), False)] > 0:
        one_pat = re.compile(
            r'\b((?:reduc(?:e[sd]?|ing)|approach(?:es|ing|ed)?|tend(?:s|ed|ing)?|converg(?:e[sd]?|ing)'
            r'|equal(?:s|ed)?|close|near|becom(?:e[sd]?|ing))(?:\s+to)?\s+)(?:unity|one)\b', re.I)
        def _consume_one(m):
            if extra[(Decimal(1), False)] > 0:
                extra[(Decimal(1), False)] -= 1
                return m[1] + '1'
            return m[0]
        a = one_pat.sub(_consume_one, a)
    if extra[(Decimal(1), False)] > 0:
        for nth in re.findall(r'\bevery\s+(\d+)(?:st|nd|rd|th)\b', a, re.I):
            if extra[(Decimal(1), False)] <= 0:
                break
            zh_every = re.compile(rf'(每\s*{re.escape(nth)}\s*个[^。，；\n]{{0,16}}?中(?:有)?\s*)1(\s*个)')
            if zh_every.search(b):
                b = zh_every.sub(r'\g<1>一\g<2>', b, count=1)
                extra[(Decimal(1), False)] -= 1
    if extra[(Decimal(0), False)] > 0:
        zero_pat = re.compile(
            r'\b((?:at|to|near|equal(?:s|ed)?\s+to|approach(?:es|ing|ed)?|tend(?:s|ed|ing)?\s+to'
            r'|reduc(?:e[sd]?|ing)\s+to|from)\s+)zero\b|\bzero(?=\s+(?:concentration|value|slope|intercept|point|order|level|rate|offset|shift|bias|field|pressure|temperature|energy|current|voltage|density|frequency))',
            re.I)
        def _consume_zero(m):
            if extra[(Decimal(0), False)] > 0:
                extra[(Decimal(0), False)] -= 1
                return (m[1] or '') + '0'
            return m[0]
        a = zero_pat.sub(_consume_zero, a)
    # Match spelled-out English cardinal words ("two".."twenty", plus quantifier "one")
    # ONLY against unmatched positive integer surpluses in the translation (never decimals,
    # percentages, impersonal pronoun "one can/finds", or wrong values like "three" -> "4").
    _cardinal_words = {
        'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5,
        'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10,
        'eleven': 11, 'twelve': 12, 'thirteen': 13, 'fourteen': 14,
        'fifteen': 15, 'sixteen': 16, 'seventeen': 17, 'eighteen': 18,
        'nineteen': 19, 'twenty': 20,
    }
    if any(extra[(Decimal(n), False)] > 0 for n in range(1, 21)):
        _impersonal_one = re.compile(
            r'^\s+(?:can|may|might|could|should|would|will|must|has|have|had|is|was|were|'
            r'finds?|sees?|obtains?|gets?|notes?|observes?|expects?|assumes?|considers?|'
            r'defines?|uses?|needs?|wants?|another|other|hand)\b', re.I
        )
        _cardinal_pat = re.compile(r'\b(' + '|'.join(_cardinal_words) + r')\b', re.I)
        def _consume_cardinal(m):
            word_low = m[1].lower()
            n = _cardinal_words[word_low]
            k = (Decimal(n), False)
            if extra[k] <= 0:
                return m[0]
            after = a[m.end():m.end() + 24]
            before = a[max(0, m.start() - 16):m.start()]
            # Never consume a cardinal word that is part of a scaled magnitude ("two thousand")
            # or a hyphenated compound number ("twenty-five", "thirty-two").
            if re.match(r'^\s+(?:hundred|thousand|million|billion|trillion)\b', after, re.I):
                return m[0]
            if re.match(r'^[-–‐‑](?:one|two|three|four|five|six|seven|eight|nine)\b', after, re.I):
                return m[0]
            if re.search(r'\b(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)[-–‐‑]$', before, re.I):
                return m[0]
            if n == 1:
                if _impersonal_one.match(after):
                    return m[0]
                if not (re.search(r'\b(?:only|each|any)\s+$', before, re.I)
                        or re.match(r'\s+(?:of\b|[a-z]{3,}\b)', after, re.I)):
                    return m[0]
            extra[k] -= 1
            return str(n)
        a = _cardinal_pat.sub(_consume_cardinal, a)
    if Counter(map(key,NUMBER.finditer(a))) != Counter(map(key,NUMBER.finditer(b))):
        # Normalize PDF kerning-split digit groups (e.g. "90 0 0 0" -> "90000", "25 591" -> "25591")
        # and line-wrapped hex commit hashes ONLY when the joined token matches an unmatched surplus
        # token in the translation (never masking merged unrelated numbers like "1 2" -> "12").
        surplus = Counter(map(key, NUMBER.finditer(b))) - Counter(map(key, NUMBER.finditer(a)))
        def _join_spaced_digits(m):
            parts = m[0].split()
            joined = "".join(parts)
            # Require either >=4 total digits with >=3 kerning-split parts or standard thousand grouping
            # (never join two short unrelated numbers like "1 2" -> "12").
            is_thousand_group = len(parts) >= 2 and all(len(p) == 3 for p in parts[1:]) and len(parts[0]) <= 3
            is_kerning_split = len(joined) >= 4 and len(parts) >= 3
            if not (is_thousand_group or is_kerning_split):
                return m[0]
            k = (Decimal(joined), False)
            if surplus[k] > 0 and re.search(rf'(?<!\d){re.escape(joined)}(?!\d)', b):
                surplus[k] -= 1
                return joined
            return m[0]
        a = re.sub(r'(?<![\w.])\d{1,3}(?:\s+\d{1,3})+(?![\w]|\.\d)', _join_spaced_digits, a)
        def _join_hex_hash(m):
            joined = re.sub(r'\s+', '', m[0])
            if (len(joined) >= 12 and re.search(r'[a-fA-F]', joined)
                    and re.search(rf'(?<![A-Za-z0-9]){re.escape(joined)}(?![A-Za-z0-9])', b)):
                return joined
            return m[0]
        a = re.sub(r'(?<![A-Za-z0-9])[0-9a-fA-F]{5,}(?:\s+[0-9a-fA-F]{4,})+(?![A-Za-z0-9])', _join_hex_hash, a)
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
