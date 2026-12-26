"""Conservative bibliography boundaries for document translation."""
from __future__ import annotations

import re

from linguafloat.document_core import DocumentError


HEADING = re.compile(r"^(?:(?:\d+(?:\.\d+)*|[IVXLCDM]+)[.、)\s]+)?(?:references|bibliography|works cited|参考文献|参考资料|引用文献)\s*[:：]?$", re.I)
LABEL = re.compile(r"^\s*(?:\[(\d{1,3})\]|(\d{1,3})(?:\.(?!\d)|\)(?!\s*[:;,])|、)|\((\d{1,3})\))\s*")
NUMBER = re.compile(LABEL.pattern + r"\S")
AUTHOR = re.compile(r"(?:[^\W\d_][\w'’\-]+(?:\s+[^\W\d_][\w'’\-]+)*,\s*(?:[A-Z]\.(?:[\s\-–])*){1,4})"
                    r"|(?:(?:[A-Z]\.(?:[\s\-–])*){1,4}[^\W\d_][\w'’\-]+)")
_CITATION_LEADIN = re.compile(
    r"^(?:(?:for\s+(?:a\s+)?(?:recent\s+)?reviews?,?\s+)?see(?:\s+also)?(?:,?\s*e\.g\.|,\s*for\s+example)?,?\s+)",
    re.I,
)


# 页码可带刊号、文章号或总页数：246601-4、L041402-4、Page 4 of 18。
FOLIO = re.compile(r'(?:page\s*|[A-Z]{1,2}(?=\d))?\d+(?:[-–]\d+)?(?:\s+of\s+\d+)?', re.I)
DOI = re.compile(r"\b(?:doi\s*:\s*|(?:dx\.)?doi\.org/)?10\.\d{4,9}/[^\s<>]+", re.I)
_NAME_WORD = r"[^\W\d_]+(?:[-'’][^\W\d_]+)*"
_SURNAME = rf"{_NAME_WORD}(?:\s+{_NAME_WORD}){{0,3}}?"
_NAME_INITIALS = rf"{_SURNAME}\s+[A-Z]{{1,4}}(?:-[A-Z]{{1,3}})?"
COMPACT_AUTHORS = re.compile(rf'^(?:{_NAME_INITIALS}(?:,\s*|\s+and\s+))*{_NAME_INITIALS}(?:,?\s+et\s+al)?\.\s+')
JOURNAL_LOCATOR = re.compile(r'\b[^\W\d_][\w .&()\-]{0,75}\.?\s+(?:18|19|20)\d{2};\s*'
                             r'(?:[A-Z]\s+)?\d+(?:\(\d+\))?(?:\s*:\s*[A-Za-z]{0,5}\d+|\.(?=\s+https?://))')
COMPACT_CITATION = re.compile(
    r"^[^\W\d_][\w'\-]+\s+[A-Z]{1,3}(?:\s*(?:,|&|\band\b)\s*"
    r"[^\W\d_][\w'\-]+\s+[A-Z]{1,3})*\s+(?:18|19|20)\d{2}\s+"
    r"(?:[A-Z][A-Za-z]*\.?\s+){2,10}\d{1,4}\s+(?:[A-Za-z]?\d{4,}|\d+[-\u2013]\d+)\.?\s*$")

_YEAR = r"(?:18|19|20)\d{2}"
_DOTTED_NAME = rf"{_SURNAME},\s*(?:[A-Z]\.\s*){{1,4}}"
_AUTHOR_DATE = re.compile(rf"^{_DOTTED_NAME}(?:(?:,\s*(?:and\s+)?|and\s+|&\s*){_DOTTED_NAME})*"
                          rf"(?:et\s+al\.\s*)?(?:\({_YEAR}[a-z]?\)|{_YEAR}[a-z]?\.)\s+\S")
_VOLUME_LOCATOR = re.compile(r"\.\s*[^\W\d_][\w .&'-]{1,75},?\s+\d{1,4}(?:\(\d{1,3}\))?,\s*"
                             r"[A-Za-z]?\d+\s*[-\u2013\u2212]\s*[A-Za-z]?\d+\b")
_PREFIX_YEAR_LOCATOR = re.compile(rf"^{_YEAR}[a-z]?\.\s+.+\b[A-Z][\w. &'-]{{1,75}}(?:\s*\([A-Za-z .&-]{{1,25}}\))?\s+\d{{1,4}}"
                                  r"(?:\(\d+\))?:\s*(?:[A-Za-z]?\d+\s*[-\u2013\u2212]\s*[A-Za-z]?\d+|[A-Za-z]?\d{4,}|"
                                  r"[A-Za-z]?\d{1,3}(?=\.\s+(?:https?://(?:dx\.)?doi\.org/|doi:\s*)10\.\d{4,9}/))\.")
_PATENT_AFTER_DATE = re.compile(
    rf"^(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+{_YEAR}"
    r"\.\s+.{5,300}\.\s+(?:[A-Z]{2}\s+)?patent\s+(?:no\.\s*)?\d{5,}[A-Z]?\d?\.?\s*$", re.I)
_PUBLISHER_PAGES = re.compile(rf"\b(?:University Press|Academic Press|Wiley|Springer|Elsevier);\s*{_YEAR}\."
                              r"\s*pp?\.\s*\d+\s*[-\u2013\u2212]\s*\d+\.", re.I)
_DATED_VOLUME = re.compile(rf"\.\s*(?:[A-Z][\w-]*\.?\s+){{1,6}}{_YEAR};\s*\d{{1,4}}\s*\.?\s*$")
_ONLINE_FIRST = re.compile(rf"\.\s*(?:{_NAME_WORD}\.?\s+){{1,10}}{_YEAR}\s*\.\s*(?:Epub|Published) ahead of print\.?\s*$", re.I)
_JOURNAL_YEAR = re.compile(rf"\.\s*(?:[A-Z][a-z]*\.?\s+){{1,6}}{_YEAR}\s*[.;]?\s*$")
_PAGES = r"(?:,\s*pp?\.\s*\d+(?:\s*[-\u2013\u2212]\s*\d+)?)?"
_ONLINE_SUFFIX = r"(?:\s*(?:\[Online\]\.?(?:\s*Available:)?\s*)?(?:https?://|(?:doi\s*:\s*)?10\.\d{4,9}/)\S+)?"
_TYPED_SOURCE = re.compile(
    r"(?:\b(?:technical\s+report|tech\.\s*rep\.|report)\s+(?:no\.?\s*)?"
    r"(?=[A-Z0-9./-]*\d)[A-Z0-9]+(?:[-./][A-Z0-9]+)*"
    r"|\b(?:(?:[A-Z]{2}|U\.S\.|United States)\s+)?patent\s+(?:no\.?\s*)?"
    r"(?:[A-Z]{1,2}\s*)?(?:\d{1,3}(?:,\d{3})+|\d{4,})(?:\s*[A-Z]\d?)?"
    r"|\b(?:doctoral dissertation|ph\.?\s*d\.?\s+thesis|master['\u2019]?s thesis)\s*,\s*[^,]{3,120})"
    rf"{_PAGES}\s*,\s*{_YEAR}\s*\.?{_ONLINE_SUFFIX}$", re.I)
_CITED_TITLE = re.compile(r'[,;.]\s*["\u201c][^"\u201d]+["\u201d]\s*[,.;]?\s*$')
_INSTITUTIONAL_AUTHOR = re.compile(
    r"^[^,]{3,120}\b(?:University|Laboratory|Institute|Foundation|Department|Center|Centre|"
    r"Accelerator|Agency|Council|Association|Ltd\.|Inc\.),\s*(?=[\"\u201c])", re.I)
_GROUP_AUTHOR = re.compile(r"^(?:[A-Z][A-Za-z'-]*\s+){1,10}(?:[A-Z][a-z]+)?"
                           r"(?:Consortium|Collaboration|Study Group|Working Group)\.\s+\S")
_DATED_ONLINE_SOURCE = re.compile(rf"\b{_YEAR}\s*\.?\s*(?:\[Online\]\.?(?:\s*Available:)?\s*)?https?://", re.I)
_REPEATED_AUTHOR = re.compile(r"^(?:(?:[\u2013\u2014]\s*){1,3}|-{2,3})\s*[,;.]\s*")


def _section_text(text):
    # A single publisher ornament, not arbitrary leading punctuation or words.
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"^[■▪●◆]\s*", "", text)


def is_heading(text):
    return bool(HEADING.fullmatch(_section_text(text)))


def unconfirmed_headings(document, control):
    """Report conflicting evidence, without declaring the whole page a bibliography."""
    pending=[]
    for number,page in enumerate(document,1):
        control.checkpoint()
        lines=page.get_text('text',sort=True).splitlines()
        for i,line in enumerate(lines):
            if not is_heading(line):continue
            tail=' '.join(lines[i+1:])
            dois=len(set(DOI.findall(tail)))
            locators=len(JOURNAL_LOCATOR.findall(tail))
            if dois>=2 or locators>=2:
                pending.append(f'原始第 {number} 页：“{line.strip()}”后有 {dois} 个 DOI、{locators} 处期刊卷页线索，但未确认文献边界；未跳过整页，请复核该区。')
                break
    return pending


def numbered_evidence(lines):
    values = [int(next(g for g in m.groups() if g)) for text in lines if (m := NUMBER.match(text))]
    return any(a == 1 and b == 2 for a, b in zip(values, values[1:]))


def _digital_lines(page, *, textpage=None):
    import pymupdf as f
    rows = []
    if textpage is not None:
        raw_dict = page.get_text("dict", textpage=textpage)
    else:
        raw_dict = page.get_text("dict", flags=f.TEXTFLAGS_DICT & ~f.TEXT_PRESERVE_IMAGES)
    for block in raw_dict["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["text"].strip()]
            row = dict(text="".join(s["text"] for s in line["spans"]), box=line["bbox"],
                       size=max((s["size"] for s in spans), default=0),
                       horizontal=line.get("dir", (1, 0)) == (1, 0),
                       bold=bool(spans) and all(s.get("flags", 0) & 16 for s in spans))
            if len(spans) > 1 and spans[0]['font'] != spans[1]['font']:
                row['leading_label'] = spans[0]['text'].strip().rstrip(':')
            if (row['horizontal'] and len(spans)>1 and spans[0]['text'].strip() in {'■','▪','●','◆'}
                    and is_heading(row['text']) and spans[0]['size']>max(s['size'] for s in spans[1:])*1.5):
                # A decorative bullet's font box can start on the previous
                # line. Cut only in demonstrably blank space after that line.
                import pymupdf as f
                x,y,x2,y2=row['box']; title_top=min(s['bbox'][1] for s in spans[1:])
                ends=[p['box'][3] for p in rows if p['horizontal'] and p['box'][0]<x2
                      and p['box'][2]>x and p['box'][1]<y<p['box'][3]<title_top-3]
                if ends and not page.rotation:
                    cut=(max(ends)+title_top)/2
                    band=page.get_pixmap(matrix=f.Matrix(2,2),colorspace=f.csGRAY,alpha=False,
                                         clip=f.Rect(x,cut-1,x2,title_top-.5))
                    if band.samples and min(band.samples)>=248:
                        row['box']=(x,cut,x2,y2)
            # Some digital pages encode each word as a line beginning with a
            # microscopic space at the preceding word's endpoint. Check the
            # visible word as well: a spacer alone must never bridge columns.
            lead = line['spans'][0] if line['spans'] else None
            if (rows and spans and row['horizontal'] and rows[-1]['horizontal'] and lead['text'] == ' '
                    and lead['size'] <= .01 and abs(row['size'] - rows[-1]['size']) < .1):
                prev = rows[-1]; x,y,x2,y2 = prev['box']; a,b,c,d = row['box']
                if (abs(a-x2) <= .25 and abs(y-b) <= .25 and abs(y2-d) <= .25
                        and -.25 <= spans[0]['bbox'][0]-x2 <= row['size']*.75):
                    prev.update(text=prev['text']+row['text'], box=(x,min(y,b),max(x2,c),max(y2,d)),
                                bold=prev['bold'] and row['bold'])
                    continue
            # Some publishers put raised numbers on a shared baseline and do
            # not mark them as superscripts. Require a separate, smaller run.
            if len(spans) >= 2 and line.get("dir", (1, 0)) == (1, 0):
                label, rest = spans[0], spans[1:]
                body_size = max(s["size"] for s in rest)
                if (re.fullmatch(r"[1-9]\d{0,2}", label["text"].strip())
                        and .5 * body_size <= label["size"] <= .85 * body_size
                        and 0 <= rest[0]["bbox"][0] - label["bbox"][2] <= body_size):
                    row.update(citation_number=int(label["text"].strip()),
                               label_right=label["bbox"][2],
                               citation_text="".join(s["text"] for s in rest).strip())
            rows.append(row)
    # PDF text extraction can separate a hanging label ("1.\t") from its
    # author on the same baseline. Join only a nearby, same-sized text run;
    # never bridge a column gutter or attach a number to the following line.
    consumed = set()
    for row in rows:
        if not row["horizontal"] or not LABEL.fullmatch(row["text"]):
            continue
        x0, y0, x1, y1 = row["box"]
        candidates = [r for r in rows if r is not row and id(r) not in consumed
                      and r["horizontal"] and not LABEL.match(r["text"])
                      and 0 <= r["box"][0] - x1 <= row["size"] * 3
                      and abs(r["box"][1] - y0) <= 1.5
                      and abs(r["size"] - row["size"]) <= row["size"] * .2]
        if not candidates:
            continue
        body = min(candidates, key=lambda r: r["box"][0])
        row.update(text=row["text"].rstrip() + " " + body["text"],
                   box=(x0, min(y0, body["box"][1]), body["box"][2], max(y1, body["box"][3])),
                   bold=row["bold"] and body["bold"])
        consumed.add(id(body))
    rows = [r for r in rows if id(r) not in consumed]
    # Bare labels also occur in ordinary lists. Normalize diagnostic text only
    # for consecutive author-led entries with a dated, hanging publication.
    confirmed, candidates = set(), []
    for idx, row in enumerate(rows):
        match = re.match(r'^(\d{1,3})\s+(.*)', row['text'].strip())
        if not (match and row['horizontal'] and (AUTHOR.match(match[2]) or re.fullmatch(r'[A-Z]\.',match[2]))):
            continue
        candidates.append((idx, row, int(match[1]), match[2]))
        body = [match[2]]; x,y = row['box'][:2]; prev = y; size = row['size']
        for part in rows[idx+1:idx+15]:
            px,py = part['box'][:2]
            if not (part['horizontal'] and 2 < px-x < size*4 and 0 < py-prev < size*2.3):
                break
            body.append(part['text']); prev = py
        citation = ' '.join(body)
        if len(body)>1 and _bibliographic_entry(citation):
            confirmed.add(idx)
    groups=[]
    for item in candidates:
        _,r,n,_ = item
        if not groups or not (groups[-1][-1][2]+1==n and 0<r['box'][1]-groups[-1][-1][1]['box'][1]<r['size']*24
                and abs(r['box'][0]-groups[-1][-1][1]['box'][0])<r['size']):
            groups.append([])
        groups[-1].append(item)
    for group in groups:
        if sum(idx in confirmed for idx,_,_,_ in group)>=2:
            for _,r,num,text in group: r['text']=f'{num}. {text}'
    return rows


def _bibliographic_publication(text):
    """A dated publication suffix, independent of a possibly wrapped author."""
    year = re.search(r"\((?:18|19|20)\d{2}[a-z]?\)", text)
    publication = re.search(r"\b(?:arXiv|Journal|Proceedings)\b"
                             r"|\b[^\W\d_][\w. -]*(?:\s*\([A-Z][A-Za-z. ]{1,23}\))?,?\s+\d{1,4}"
                             r"(?:\s*\(\d{1,4}(?:[-\u2013]\d{1,4})?\))?,\s*[A-Za-z]*\d", text, re.I)
    # ACS and similar styles put a bare year before volume and pages/article ID.
    # A bare year or a URL alone must not turn an instruction into a citation.
    dated_publication = re.search(
        r"\b[^\W\d_][\w. &'’:\-]*(?:\s*\([A-Za-z. ]{1,24}\))?,?\s+(?:18|19|20)\d{2},\s*"
        r"\d{1,4}(?:\s*\(\d{1,3}\))?,\s*(?:No\.\s*)?[A-Za-z]*\d+\b", text)
    # IEEE places the bare year after explicitly labelled volume and pages.
    ieee_publication = re.search(
        r"\b[^\W\d_][\w. &'\u2019:\-]*,\s*vol\.\s*\d+"
        r"(?:\s*,\s*no\.\s*\d+)?\s*,\s*pp?\.\s*\d+"
        r"(?:\s*[-\u2013\u2212]\s*\d+)?\s*,\s*(?:18|19|20)\d{2}[a-z]?"
        r"(?=[.,;\s]*(?:$|doi\b|https?://))", text, re.I)
    # Elsevier-style volume (year) page range, sometimes with a supplement.
    # Require a journal-like suffix, not just a year or an isolated number.
    volume_year_pages = year and re.search(
        r",\s*[A-Za-z][\w. &'’\-]{1,80}\s+\d{1,4}(?:\s+Suppl\.?(?:\s+\d+)?)?"
        r"\s*\((?:18|19|20)\d{2}[a-z]?\)\s*[A-Za-z]?\d+(?:,\d{3})*\s*[-–−]\s*[A-Za-z]?\d+(?:,\d{3})*\b",text)
    # Some journals omit the article title or pages; books can name a publisher.
    dated_source = year and re.search(
        r"\b(?:Journal|Proceedings|Press|Nature|Science)(?:\s+\d{1,4}(?:\s*\(\d{1,3}\))?)?\s*"
        r"\((?:18|19|20)\d{2}[a-z]?\)\s*[.,;]?\s*$", text)
    # The issue can precede a parenthesized year, independently of whether
    # the publisher prints a page range, article ID, or no locator at all.
    issue_year = re.search(
        rf"[,.;]\s+[A-Z][\w&'\u2019-]*\.?(?:\s+(?:[A-Z][\w&'\u2019-]*\.?|of|the|and|for)){{0,9}}"
        rf"\s+\d{{1,4}}\s*\(\d{{1,4}}(?:\s*[-\u2013\u2212]\s*\d{{1,4}})?\)"
        rf"\s*\({_YEAR}[a-z]?\)(?:\s*,?\s*[A-Za-z]?\d+(?:\s*[-\u2013\u2212]\s*[A-Za-z]?\d+)?)?"
        rf"\s*[.,;]?{_ONLINE_SUFFIX}\s*$", text)
    dated_publisher = re.search(
        rf"\b(?:University Press|Academic Press|Springer|Elsevier|(?:John )?Wiley(?:\s*&\s*Sons)?),\s+{_YEAR}\b", text)
    # 物理类书目把出版社、地点和年份一起放进句末括号：(CRC Press, Boca Raton, FL, 2019)。
    bracketed_publisher = re.search(
        rf"\([^()]*\b(?:Press|Springer|Wiley|Elsevier|World Scientific|North[- ]Holland|McGraw[- ]Hill"
        rf"|Benjamin|Addison[- ]Wesley|Pergamon|Dover|Publish(?:ers?|ing))\b[^()]*,\s*{_YEAR}\)\s*[.,;]?", text)
    issue_without_pages = year and re.search(
        r"\b[A-Z][A-Za-z. &'\-]+,?\s+\d{1,4}\(\d{1,4}\)\.\s*$", text)
    # APS / Reviews of Modern Physics author-year style: ", 2011, Phys. Rev. Lett. 107, 096601."
    aps_dated_publication = re.search(
        r",\s*(?:18|19|20)\d{2}[a-z]?,\s+"
        r"[A-Z][A-Za-z.&'\u2019-]*(?:\s+(?:[A-Z][A-Za-z.&'\u2019-]*|of|the|and|for|in)){0,7}\s+"
        r"\d{1,4}(?:\([A-Za-z0-9\-\u2013]{1,12}\))?,\s*(?:[A-Za-z]*\d+[A-Za-z]?\d*)(?:\s*[-\u2013\u2212]\s*[A-Za-z]*\d+)?\b", text)
    arxiv_id = re.search(r"\barXiv:\s*(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?\b", text, re.I)
    vancouver_publication = re.search(
        r"\b(?:18|19|20)\d{2};\s*\d{1,4}(?:\s*\([^)]{1,20}\))?\s*:\s*[A-Za-z]?\d+", text)
    return bool(DOI.search(text) or arxiv_id or vancouver_publication or (year and publication) or dated_publication or issue_without_pages
                or ieee_publication or volume_year_pages or issue_year or dated_source or dated_publisher
                or aps_dated_publication or bracketed_publisher)


def _typed_publication(text):
    # A mention of a patent or report in prose is not a publication suffix.
    source = _TYPED_SOURCE.search(text)
    return bool(source and _CITED_TITLE.search(text[:source.start()]))


def _bibliographic_entry(text):
    """Independent author, date and publication evidence, including Unicode names."""
    text = re.sub(r"(?<=[^\W\d_])-\s+(?=[a-z])", "-", text)
    text = _CITATION_LEADIN.sub("", text.strip(), count=1)
    compact = COMPACT_AUTHORS.match(text)
    personal_author = AUTHOR.match(text) or compact
    institution = _INSTITUTIONAL_AUTHOR.match(text)
    author_date = _AUTHOR_DATE.match(text)
    return bool((personal_author or institution) and _typed_publication(text)
                or institution and _DATED_ONLINE_SOURCE.search(text)
                or _GROUP_AUTHOR.match(text) and DOI.search(text)
                or AUTHOR.match(text) and _bibliographic_publication(text) or COMPACT_CITATION.fullmatch(text)
                or author_date and _VOLUME_LOCATOR.search(text, author_date.end()-2)
                or (personal_author or re.match(rf'^{_SURNAME},\s*[A-Z]{{1,4}}\.[;,]', text))
                and _PUBLISHER_PAGES.search(text)
                or compact and (JOURNAL_LOCATOR.search(text) or _ONLINE_FIRST.search(text)
                    or _DATED_VOLUME.search(text) or _PREFIX_YEAR_LOCATOR.match(text[compact.end():])
                    or _PATENT_AFTER_DATE.match(text[compact.end():])
                    or re.search(r"\barXiv:\s*(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?\b", text, re.I)
                    or re.search(r"\b(?:Proceedings|Conference|Symposium|Workshop)\b.+\b(?:18|19|20)\d{2}\b|\b(?:18|19|20)\d{2}\b.+\b(?:Proceedings|Conference|Symposium|Workshop)\b", text)
                    or re.search(
                    r'\b(?:University Press|Academic Press|Wiley|Springer|Elsevier);\s*'
                    r'(?:[^:;]{3,65}:\s*)?(?:18|19|20)\d{2}\.\s*$', text)))


def _aligned_author_entries(lines):
    # Flush-left and first-line-indent bibliographies do not satisfy the
    # hanging-indent detector. Require repeated complete journal citations.
    name = r"[^\W\d_][\w'’\-]+(?:\s+[^\W\d_][\w'’\-]+){0,2}?,?\s+[A-Z](?:\.|[A-Z]{0,3}(?=\s|,))"
    author = re.compile(r'^'+name+r'.{0,75}?(?:,\s*|\s+&\s+|\s+and\s+)'+name)
    journal = re.compile(r'\b[A-Z][A-Za-z. &]{1,65}\s+\d{1,4}\s*[:,]\s*(?:[A-Za-z]?\d+\s*[-–−]\s*\d+|[a-z]\d{3,}|\d{5,})\b')
    starts=[i for i,r in enumerate(lines) if r.get('horizontal') and r.get('size',0)>0 and author.match(r['text'].strip())]
    good=[]; consumed=set()
    for i in starts:
        if i in consumed:continue
        row=lines[i]; group=[row]; size=row['size']; x=row['box'][0]
        for r in lines[i+1:i+13]:
            if (not r.get('horizontal') or abs(r.get('size',0)-size)>size*.25 or abs(r['box'][0]-x)>size*2.5
                    or not -1<=r['box'][1]-group[-1]['box'][1]<=size*1.95):break
            if author.match(r['text'].strip()) and abs(r['box'][0]-x)<2 and any(re.search(r'\(\d{4}[a-z]?\)',g['text']) for g in group):break
            group.append(r)
        text=re.sub(r'(?<=[a-z])-\n(?=[a-z])','','\n'.join(r['text'].strip() for r in group)).replace('\n',' ')
        date=re.search(r'\((?:18|19|20)\d{2}[a-z]?\)',text)
        if len(group)>=2 and date and journal.search(text[date.end():]):
            good.append(row);consumed.update(range(i+1,i+len(group)))
    return [r for r in good if sum(abs(r['box'][0]-s['box'][0])<=2 for s in good)>=2]


def _merge_same_baseline_rows(rows):
    """Merge justified same-baseline word fragments into new row dicts without mutating _digital_lines."""
    if len(rows) < 2:
        return list(rows)
    ordered = sorted(rows, key=lambda r: (r["box"][1], r["box"][0]))
    merged = []
    for row in ordered:
        if (merged and row.get("horizontal") and merged[-1].get("horizontal")
                and row.get("size", 0) > 0 and merged[-1].get("size", 0) > 0):
            prev = merged[-1]
            size = prev["size"]
            px0, py0, px1, py1 = prev["box"]
            rx0, ry0, rx1, ry1 = row["box"]
            gap = rx0 - px1
            if (abs(ry0 - py0) <= size * 0.3 and abs(ry1 - py1) <= size * 0.3
                    and abs(row["size"] - size) <= size * 0.15
                    and -1.0 <= gap <= size * 1.5):
                sep = "" if (prev["text"].endswith(" ") or row["text"].startswith(" ")) else " "
                merged[-1] = dict(
                    prev,
                    text=prev["text"] + sep + row["text"],
                    box=(min(px0, rx0), min(py0, ry0), max(px1, rx1), max(py1, ry1)),
                )
                continue
        merged.append(dict(row))
    return merged


def _author_year_citations(lines):
    """Confirm digital authors with hanging, independently complete citations."""
    lines = _merge_same_baseline_rows(lines)
    authors = [r for r in lines if r.get("horizontal") and r.get("size", 0) > 0
               and (AUTHOR.match(r["text"].strip()) or COMPACT_CITATION.fullmatch(r["text"].strip()))]
    if not authors:
        return _aligned_author_entries(lines)
    left = min(r["box"][0] for r in authors)
    anchors = [r for r in authors if abs(r["box"][0] - left) <= 3]
    confirmed = []
    for index, anchor in enumerate(anchors):
        if _bibliographic_entry(anchor['text'].strip()):
            confirmed.append(anchor)
            continue
        bottom = anchors[index + 1]["box"][1] if index + 1 < len(anchors) else float("inf")
        rows = []
        for r in lines:
            if not anchor["box"][1] <= r["box"][1] < bottom:
                continue
            if rows and r["box"][1] - rows[-1]["box"][3] > max(8, anchor["size"] * 1.5):
                break
            rows.append(r)
        if (len(rows) >= 2 and all(r.get("horizontal") and r["box"][0] >= left - 3 for r in rows)
                and any(r["box"][0] > left + max(3, anchor["size"] * .7) for r in rows[1:])
                and _bibliographic_entry(" ".join(r["text"].strip() for r in rows))):
            confirmed.append(anchor)
    if len(confirmed)>=2:return confirmed
    return _aligned_author_entries(lines) or confirmed


def _scanned_bibliographic_rows(rows):
    return [
        r for r in rows
        if r.get("horizontal") and r.get("confidence", 0) >= .95
        and _bibliographic_entry(r["text"].strip())
    ]


def _author_year_right_top(lines, split, left_anchors, *, scanned=False):
    right = [r for r in lines if r["box"][0] >= split]
    if scanned:
        citations = _scanned_bibliographic_rows(right)
        if len(citations) < 2:
            return None
        first_y = citations[0]["box"][1]
        # Include any immediate continuation lines from the bottom of the left column
        # sitting right above the first right-column entry (below running header band).
        prefix = [r for r in right if r["box"][1] < first_y and r["box"][1] > 60
                  and first_y - r["box"][3] <= 32]
        return prefix[0]["box"][1] if prefix else first_y
    citations = _author_year_citations(right)
    if len(citations) < 2:
        return None
    first = citations[0]
    top = first["box"][1]
    prefix = [r for r in right if r["box"][1] < top and not (
        r['text'].strip().isdigit() and r['box'][0] > first['box'][0]+(first['box'][2]-first['box'][0])*.7
        and top-r['box'][3] > first['size']*2)]
    if not prefix:
        return top
    # Join a hanging title across the gutter only when the unfinished left
    # entry gains its missing publication from the right-column prefix.
    left = [r for r in lines if r["box"][0] < split and r["box"][1] >= left_anchors[-1]["box"][1]
            and not r["text"].strip().isdigit()]
    starts = [i for i, r in enumerate(left) if abs(r["box"][0] - left_anchors[-1]["box"][0]) <= 3
              and AUTHOR.match(r["text"].strip())]
    if starts:
        tail = " ".join(r["text"].strip() for r in left[starts[-1]:])
        suffix = " ".join(r["text"].strip() for r in prefix)
        size = first["size"]
        # A journal name alone can already pass _bibliographic_entry even
        # though its terminal volume and page range still cross the gutter.
        joined = tail + ' ' + suffix
        finishes_pages = (not tail.rstrip().endswith('.') and re.search(
            r',\s*\d{1,4},\s*\d{1,6}\s*(?:[-–−]|e)\s*\d{1,6}\.\s*$', joined))
        if ((not _bibliographic_entry(tail) or finishes_pages) and _bibliographic_entry(joined)
                and all(r["horizontal"] and r["box"][0] > first["box"][0] + max(3, size * .7)
                        and abs(r["box"][0] - prefix[0]["box"][0]) <= 3
                        and abs(r["size"] - size) <= size * .2 for r in prefix)
                and all(b["box"][1] - a["box"][3] <= max(12, size * 2)
                        for a, b in zip(prefix, prefix[1:] + [first]))
                and (suffix[:1].islower() or re.match(r"[\d(]", suffix))):
            return prefix[0]["box"][1]
    return top


def _numbered_citation_evidence(texts, start=None, count=2):
    """Use labels to group lines, then require independent citation metadata."""
    entries, current = [], []
    for text in texts:
        match = None if DOI.match(text.strip()) else NUMBER.match(text)
        if match:
            if current:
                entries.append((number, " ".join(current)))
                if len(entries) == count:
                    break
            number = int(next(g for g in match.groups() if g))
            if start is not None and number != len(entries) + start:
                return False
            current = [LABEL.sub("", text, count=1)]
        elif current:
            current.append(text)
    else:
        if current:
            entries.append((number, " ".join(current)))
    if len(entries) != count:
        return False
    previous = None
    for number, text in entries:
        if not _numbered_entry(text, number, previous):
            return False
        previous = number
    return True


def _numbered_entry(text, number, previous):
    # A ditto mark borrows author evidence only from the confirmed preceding entry.
    return (_bibliographic_entry(text) or previous == number - 1 and _REPEATED_AUTHOR.match(text)
            and (_typed_publication(text) or _bibliographic_publication(text)))


def _citation_lines(rows):
    return [f"[{r['citation_number']}] {r['citation_text']}" if r.get('citation_number') is not None
            else r['text'] for r in rows if r.get('horizontal', True)]


def _citation_rows_without_folio(rows, page):
    # A centered, detached folio is not the final token of a publication.
    width, height = page.rect.width, page.rect.height
    last = max(rows, key=lambda r: r['box'][1], default=None)
    if last is None:
        return rows
    x0, top, x1, _ = last['box']
    if (not re.fullmatch(r'\d{1,4}', last['text'].strip()) or top < height * .8
            or abs((x0 + x1) / 2 - width / 2) > 3):
        return rows
    previous = max((r['box'][3] for r in rows if r is not last), default=top)
    if top - previous < max(15, last['size'] * 2):
        return rows
    return [r for r in rows if r is not last]


def _numbered_body_after_citations(rows):
    """An independent numbered block after real citations is not necessarily a citation."""
    starts = [i for i, row in enumerate(rows) if _reference_number(row) is not None]
    seen = False
    previous = None
    prev_row = None
    prose_endnote_streak = 0
    for start, stop in zip(starts, starts[1:] + [len(rows)]):
        row = rows[start]
        attached = [row]
        box = row.get('box')
        size = (row.get('size') or (box[3] - box[1])) if box else 0
        for part in rows[start+1:stop]:
            if size and part.get('box') and attached[-1].get('box'):
                same_line = abs(part['box'][1] - attached[-1]['box'][1]) <= 2 and part['box'][0] >= attached[-1]['box'][0] - 1
                if not same_line and (not box[0] - 3 <= part['box'][0] <= box[0] + size * 5
                                      or not 0 <= part['box'][1] - attached[-1]['box'][1] <= size * 2.5):
                    break
            attached.append(part)
        text = " ".join(_citation_lines(attached))
        clean = LABEL.sub('', text, count=1).strip()
        number = _reference_number(row)
        if _numbered_entry(clean, number, previous):
            seen = True
            previous = number
            prev_row = row
            prose_endnote_streak = 0
            continue
        prev_number = previous
        previous = None
        if seen and row.get('horizontal', True) and not _bibliographic_publication(text):
            entry = LABEL.sub('', row.get('citation_text', row['text']), count=1).strip()
            # APS/PRL bibliographies often end with a prose endnote (e.g. "[20] Alternatively, ...").
            # Require strict consecutive numbering, matching font size & column alignment, and a
            # bounded streak (<=3) so a numbered body section after References can never be swallowed.
            prev_box = prev_row.get("box") if prev_row else None
            prev_size = (prev_row.get("size") or ((prev_box[3] - prev_box[1]) if prev_box else 0)) if prev_row else 0
            geom_aligned = (
                bool(box and prev_box)
                and (not size or not prev_size or abs(size - prev_size) <= 1.0)
                and (abs(box[0] - prev_box[0]) <= 8.0 or (box[0] > prev_box[2] - 10 and (box[2] - box[0]) <= (prev_box[2] - prev_box[0]) * 1.25))
            )
            is_trailing_endnote = (
                prev_number is not None
                and number == prev_number + 1
                and prose_endnote_streak < 3
                and geom_aligned
                and bool(re.match(r'^\[\d+\]\s+\S', row.get('citation_text', row['text']).strip()))
                and not is_heading(clean)
                and not re.match(r'^(?:appendix|acknowledg|supplement|table\s+\d|fig(?:ure)?\.?\s+\d)\b', clean, re.I)
                and (
                    stop >= len(rows)
                    or (_reference_number(rows[stop]) == number + 1)
                )
            )
            if is_trailing_endnote:
                previous = number
                prev_row = row
                prose_endnote_streak += 1
                continue
            # A book without a locator can sit between confirmed references.
            # Require the independently confirmed next item before bridging it.
            title = COMPACT_AUTHORS.sub('', clean, count=1)
            book_title = re.fullmatch(r"[A-Z][\w'’ -]{2,70}:\s+[A-Z][\w'’ -]{3,85}\.", title)
            next_is_citation = (
                stop < len(rows)
                and _reference_number(rows[stop]) == number + 1
                and _numbered_citation_evidence(_citation_lines(rows[stop:]), count=1)
            )
            inline_note = (
                next_is_citation
                and number > 1
                and row.get("box") and rows[stop].get("box")
                and abs(row["box"][0] - rows[stop]["box"][0]) <= 3
                and abs((row.get("size") or 0) - (rows[stop].get("size") or 0)) <= 1.0
            )
            if not inline_note and number > 1 and re.search(r"\b(?:19|20)\d{2}\b", text):
                # Bridge two consecutive dated corporate/software/supplement citations
                # (e.g. EFSA report + Suppl article, or R Core Team + PAST software)
                # when both share the reference column geometry and lead directly to
                # a confirmed numbered citation at number + 2.
                cur_idx = starts.index(start)
                if cur_idx + 2 < len(starts):
                    mid_start, nxt_start = starts[cur_idx + 1], starts[cur_idx + 2]
                    mid_row, nxt_row = rows[mid_start], rows[nxt_start]
                    mid_text = " ".join(_citation_lines(rows[mid_start:nxt_start]))
                    if (_reference_number(mid_row) == number + 1
                            and _reference_number(nxt_row) == number + 2
                            and re.search(r"\b(?:19|20)\d{2}\b", mid_text)
                            and row.get("box") and mid_row.get("box") and nxt_row.get("box")
                            and abs(row["box"][0] - mid_row["box"][0]) <= 3
                            and abs(row["box"][0] - nxt_row["box"][0]) <= 3
                            and abs((row.get("size") or 0) - (nxt_row.get("size") or 0)) <= 1.0
                            and _numbered_citation_evidence(_citation_lines(rows[nxt_start:]), count=1)):
                        inline_note = True
            bridge = ((book_title or _JOURNAL_YEAR.search(clean)) and COMPACT_AUTHORS.match(clean) and next_is_citation) or inline_note
            if entry and not (AUTHOR.match(entry) or bridge):
                return row
    return None


def _reading_order(rows):
    """按视觉行排序：同一行里粗体卷号的字框略高，不能因此排到行首之前。"""
    bands = []
    for row in sorted(rows, key=lambda r: (r["box"][1] + r["box"][3]) / 2):
        middle = (row["box"][1] + row["box"][3]) / 2
        if bands and middle - bands[-1][0] <= max(row.get("size") or 0, 6) * .4:
            bands[-1][1].append(row)
        else:
            bands.append((middle, [row]))
    return [row for _, band in bands for row in sorted(band, key=lambda r: r["box"][0])]


def _citation_share(anchors, rows, bottom):
    """返回编号条目中能独立确认为文献的条目。"""
    confirmed = []
    for pos, anchor in enumerate(anchors):
        end = anchors[pos + 1]["box"][1] if pos + 1 < len(anchors) else bottom
        rest = _reading_order([r for r in rows if r is not anchor
                               and anchor["box"][1] - 3 <= r["box"][1] < end - 1
                               and r["box"][0] >= anchor["box"][0] - 3])
        text = LABEL.sub("", anchor["text"], count=1) + " " + " ".join(r["text"] for r in rest)
        if _bibliographic_entry(text):
            confirmed.append(anchor)
    return confirmed


def _continued_on_next_page(following, expected):
    """下一页左栏（或通栏）从 expected 起连续编号，且多数条目确为文献。"""
    if following is None:
        return False
    lines, page = following()
    if not lines:
        return False
    split = _reference_column_split(lines, page)
    rows = [r for r in lines if split is None or r["box"][0] < split]
    anchors = sorted([r for r in rows if NUMBER.match(r["text"]) and _reference_number(r) is not None],
                     key=lambda r: r["box"][1])
    if (len(anchors) < 4 or [_reference_number(r) for r in anchors]
            != list(range(expected, expected + len(anchors)))):
        return False
    return len(_citation_share(anchors, rows, page.rect.height * .94)) >= max(3, len(anchors) * .6)


def _untitled_numbered_candidate(lines, page, following=None):
    """Require a continuous bibliography in column reading order, not y order.

    Unlike the raised-label fallback, this uses four complete citations per
    column and the layout detector, so lengthy appendices need not make a
    bibliography appear in the last forty percent of the file.
    """
    split = _reference_column_split(lines, page, {"page": -1}, page.number)
    if split is None:
        # A full-width heading or figure above a real gutter is irrelevant to
        # the column starting at an independently verified bibliography tail.
        for row in lines:
            if _reference_number(row) != 1 or row['box'][0] < page.rect.width / 2:
                continue
            tail = [r for r in lines if r['box'][1] >= row['box'][1] - 1
                    and r['box'][3] < page.rect.height * .96]
            split = _reference_column_split(tail, page)
            if split is not None:
                break
    columns = [[r for r in lines if split is None or r["box"][0] < split]]
    if split is not None:
        columns.append([r for r in lines if r["box"][0] >= split])
    for index, column in enumerate(columns):
        for first in column:
            match = NUMBER.match(first["text"])
            if not match or _reference_number(first) != 1:
                continue
            groups = []
            expected = 1
            closed = False
            for offset, current in enumerate(columns[index:]):
                top = first["box"][1] if offset == 0 else page.rect.height * .025
                anchors = sorted([r for r in current if r["box"][1] >= top - 1
                                  and NUMBER.match(r["text"]) and _reference_number(r) is not None
                                  and not AFTER_REFERENCES.match(r["text"].strip())],
                                 key=lambda r: (r["box"][1], r["box"][0]))
                end = min((r['box'][1] for r in current if r['box'][1] > top
                           and _reference_section_end(r, lines, page, split, False)), default=None)
                if end is not None:
                    anchors = [r for r in anchors if r['box'][1] < end]
                def _anchors_aligned(items):
                    base_x, base_d = items[0]["box"][0], len(str(_reference_number(items[0])))
                    by_digits = {base_d: base_x}
                    for item in items[1:]:
                        d = len(str(_reference_number(item)))
                        x = item["box"][0]
                        if d in by_digits:
                            if abs(x - by_digits[d]) > 3:
                                return False
                        else:
                            # Allow right-aligned LaTeX/REVTeX labels ([1]-[9] vs [10]-[99])
                            # to shift monotonically left by at most ~0.85 * font_size per digit.
                            step = d - base_d
                            max_shift = abs(step) * max(item.get("size") or 9.0, 8.0) * 0.85 + 3.0
                            if step > 0 and not (base_x - max_shift <= x <= base_x + 3.0):
                                return False
                            if step < 0 and not (base_x - 3.0 <= x <= base_x + max_shift):
                                return False
                            by_digits[d] = x
                    return True

                if (not anchors or [_reference_number(r) for r in anchors]
                        != list(range(expected, expected + len(anchors)))
                        or not _anchors_aligned(anchors)):
                    break
                # 期刊短文常在页底只露出一到三条文献，其余在下一页。此时要求本页每条
                # 都是文献，且下一页紧接着编号并同样以文献为主。
                if len(anchors) < 4:
                    if (offset == len(columns) - index - 1 and end is None and not groups
                            and len(_citation_share(anchors, current, page.rect.height * .94)) == len(anchors)
                            and _continued_on_next_page(following, expected + len(anchors))):
                        return dict(groups=[anchors], split=split, first_column=index, continued=True)
                    break
                bottom = end if end is not None else page.rect.height * .94
                confirmed = _citation_share(anchors, current, bottom)
                # 前四条全部确认，或整栏绝大多数确认；个别学位论文、附注不否定整栏。
                if (any(r not in confirmed for r in anchors[:4])
                        and (len(anchors) < 8 or len(confirmed) < len(anchors) * .75)):
                    break
                confirmed = anchors[:4]
                groups.append(confirmed)
                expected += len(anchors)
                if end is not None:
                    closed = True
                    break
            if groups and (closed or len(groups) == len(columns) - index):
                return dict(groups=groups, split=split, first_column=index)
    return None


def _untitled_numbered_boundary(page, number, candidate, prediction):
    import pymupdf as fitz
    regions = [(prediction.names[int(b.cls)], float(b.conf), fitz.Rect([float(v)/2 for v in b.xyxy]))
               for b in prediction.boxes]
    split = candidate["split"]
    # 已由下一页的连续文献佐证时，版面模型对页底小块的置信度可以低一些。
    floor = .4 if candidate.get("continued") else None
    boxes = []
    for index, entries in enumerate(candidate["groups"], candidate["first_column"]):
        first = fitz.Rect(entries[0]["box"])
        x0, x1 = (0, page.rect.width) if split is None else (0, split) if index == 0 else (split, page.rect.width)
        centers = [(fitz.Rect(r["box"]).tl + fitz.Rect(r["box"]).br) / 2 for r in entries]
        # DocLayout-YOLO frequently tags small-font bibliography columns as 'abandon'.
        # Keep rejecting figures, tables, isolated formulas, and short running headers/footers.
        if any((name in {"figure", "table", "isolate_formula"} or (name == "abandon" and box.height < 100 and floor is None))
               and confidence >= .6
               and any(box.contains(center) for center in centers) for name, confidence, box in regions):
            return None
        plain = [box for name, confidence, box in regions
                 if ((name == "plain text" and confidence >= (floor or .8))
                     or (name == "abandon" and confidence >= (floor or .6) and (floor or box.height >= 100)))
                 and box.x0 >= x0 - 3 and box.x1 <= x1 + 3
                 and (split is not None or box.width >= page.rect.width * .5)]
        is_first_col = index == candidate["first_column"]
        if not all(any((box + (-3, -3, 3, 3)).contains(center) for box in plain) for center in centers):
            return None
        if is_first_col:
            if (not any(abs(box.y0 - first.y0) <= 6 and (box + (-3, -3, 3, 3)).contains(centers[0]) for box in plain)
                    or any(name in {"plain text", "title", "figure", "table"} and confidence >= .6
                           and box.x0 < x1 and box.x1 > x0 and box.y0 < first.y0 - 6 < box.y1
                           for name, confidence, box in regions)):
                return None
            col_top = first.y0
        else:
            # A continuation column may start with wrapped tail lines of the previous column's last citation.
            if any(name in {"title", "figure", "table"} and confidence >= .6
                   and box.x0 < x1 and box.x1 > x0 and box.y0 < first.y0
                   for name, confidence, box in regions):
                return None
            enclosing = [box.y0 for box in plain if (box + (-3, -3, 3, 3)).contains(centers[0])]
            col_top = min(enclosing) if enclosing else first.y0
        boxes.append([x0, col_top, x1, page.rect.height])
    return dict(page=number, y=boxes[0][1], title="参考文献（无标题）", scanned=False,
                column=("full" if split is None else "both" if len(boxes) == 2 else
                        "right" if candidate['first_column'] else "left"),
                boxes=boxes, evidence="untitled-numbered-citations", confirmed_entries=sum(len(g) for g in candidate["groups"]))


def _untitled_candidate(lines, number, page_count, page):
    """A narrow fallback for digital, full-width, raised-number bibliographies.

    Four aligned entries, independently dated and bibliographic, are required.
    The caller must also confirm a separate text region with the layout model.
    OCR text and ordinary numbered lists cannot satisfy this font evidence.
    """
    if number < (page_count - 1) * .6:
        return None
    for first in lines:
        if first.get("citation_number") != 1:
            continue
        top = first["box"][1]
        if not page.rect.height * .06 < top < page.rect.height * .9:
            continue
        anchors = [r for r in lines if r["box"][1] >= top and "citation_number" in r
                   and abs(r["label_right"] - first["label_right"]) < 3]
        if [r["citation_number"] for r in anchors[:4]] != [1, 2, 3, 4]:
            continue
        entries = []
        for index, row in enumerate(anchors[:4]):
            bottom = anchors[index + 1]["box"][1] if index + 1 < len(anchors) else page.rect.height * .94
            continuation = [r for r in lines if row["box"][1] < r["box"][1] < bottom
                            and r["box"][0] >= first["box"][0] - 3
                            and r["box"][2] <= first["box"][2] + 15]
            text = row["citation_text"] + " " + " ".join(r["text"] for r in continuation)
            author = re.match(r"(?:[A-Z]\.\s*){1,3}[A-Z][\w'-]+", text)
            year = re.search(r"\((?:18|19|20)\d{2}[a-z]?\)", text)
            publication = re.search(r"\b(?:Proceedings|Journal|doi|arXiv)\b|\b(?:Phys|Rev|Lett)\.|[\u201c\"][^\u201d\"]{8,}[\u201d\"]", text)
            if not (author and year and publication):
                break
            entries.append(row)
        if len(entries) == 4:
            return entries
    return None


def _untitled_boundary(page, number, entries, prediction):
    import pymupdf as fitz
    first = fitz.Rect(entries[0]["box"])
    centers = [(fitz.Rect(r["box"]).tl + fitz.Rect(r["box"]).br) / 2 for r in entries]
    regions = [(prediction.names[int(b.cls)], float(b.conf), fitz.Rect([float(v)/2 for v in b.xyxy]))
               for b in prediction.boxes]
    if any(name in {"figure", "table", "abandon", "isolate_formula"} and confidence >= .6
           and any(box.contains(center) for center in centers) for name, confidence, box in regions):
        return None
    for name, confidence, box in regions:
        if (name != "plain text" or confidence < .8 or box.width < page.rect.width * .5
                or abs(box.y0 - first.y0) > 6
                or not all((box + (-3, -3, 3, 3)).contains(center) for center in centers)):
            continue
        # The new route only accepts one broad text column, not an ambiguous
        # cut through another column, figure, table, or preceding paragraph.
        if any(other_name in {"plain text", "title", "figure", "table"} and score >= .6
               and other.y1 > first.y0 and (other.x1 < box.x0 or other.x0 > box.x1
                                           or other.y0 < first.y0 - 6)
               for other_name, score, other in regions):
            continue
        return dict(page=number, y=float(first.y0), title="参考文献（无标题）", scanned=False,
                    column="full", boxes=[[0, first.y0, page.rect.width, page.rect.height]],
                    evidence="untitled-superscript-citations", confirmed_entries=4)
    return None


def _is_repeated_margin_line(source, number, row):
    """Recognize digital running furniture, not arbitrary right-aligned text.

    Require matching text and geometry within two pages, within the outer
    six percent of both pages. Only these lines can establish publisher bands.
    """
    page = source[number]
    x0, y0, x1, y1 = row["box"]
    height, width = page.rect.height, page.rect.width
    if not (y1 <= height * .06 or y0 >= height * .94):
        return False
    text = re.sub(r"\s+", " ", row["text"]).strip()
    if not text or is_heading(text) or NUMBER.match(text):
        return False
    # Facing-page running lines can alternate between the left and right edge.
    for adjacent in (number - 1, number + 1, number - 2, number + 2):
        if not 0 <= adjacent < len(source):
            continue
        other_page = source[adjacent]
        if other_page.rotation or other_page.cropbox.x0 or other_page.cropbox.y0:
            continue
        other_height, other_width = other_page.rect.height, other_page.rect.width
        if abs(other_height - height) > 3 or abs(other_width - width) > 3:
            continue
        import pymupdf as f
        flags = f.TEXTFLAGS_DICT & ~f.TEXT_PRESERVE_IMAGES
        for block in other_page.get_text("dict", flags=flags)["blocks"]:
            for line in block.get("lines", []):
                other_text = re.sub(r"\s+", " ", "".join(span["text"] for span in line["spans"])).strip()
                box = line["bbox"]
                if (other_text == text
                        and (box[3] <= other_height * .06 or box[1] >= other_height * .94)
                        and all(abs(a - b) <= 3 for a, b in zip((x0, y0, x1, y1), box))):
                    return True
    return False


def _publisher_boxes(page, margin, other_lines):
    # Fragmented running folios contain repeated words and variable issue/page numbers.
    anchor_ids = {id(r) for r in margin}
    folio_part = re.compile(r'(?:[0-9|.,:\s\u2013-]|V\s*O\s*L)+', re.I)
    candidates = sorted((r for r in [*margin, *other_lines] if r.get('horizontal')
                         and r['box'][1] >= page.rect.height * .94
                         and (id(r) in anchor_ids or folio_part.fullmatch(r['text']))),
                        key=lambda r: r['box'][0])
    joined = set()
    for anchor in margin:
        ax, ay, _, az = anchor['box']
        if ay < page.rect.height * .94 or not anchor.get('horizontal'):
            continue
        same_line = [r for r in candidates if abs(r['box'][1]-ay) < .75 and abs(r['box'][3]-az) < .75]
        at = same_line.index(anchor)
        start, stop = at, at + 1
        distance = (az-ay) * 1.6
        while start and 0 <= same_line[start]['box'][0]-same_line[start-1]['box'][2] <= distance:
            start -= 1
        while stop < len(same_line) and 0 <= same_line[stop]['box'][0]-same_line[stop-1]['box'][2] <= distance:
            stop += 1
        group = same_line[start:stop]
        if sum(id(r) in anchor_ids and re.search(r'[A-Za-z]', r['text']) is not None for r in group) >= 2:
            joined.update(id(r) for r in group)
    margin = [*margin, *(r for r in other_lines if id(r) in joined)]
    other_lines = [r for r in other_lines if id(r) not in joined]
    # Layout paragraphs may join the two ends of a running head, or extend
    # into the blank gutter. Include that whitespace, but never unmatched ink.
    boxes = []
    for row in margin:
        x0, y0, x1, y1 = row["box"]
        band = [0, max(0, y0 - 2), page.rect.width, min(page.rect.height, y1 + 2)]
        for other in other_lines:
            a, b, c, d = other["box"]
            if b >= band[3] or d <= band[1]:
                continue
            if c <= x0:
                band[0] = max(band[0], (c + x0) / 2)
            elif a >= x1:
                band[2] = min(band[2], (a + x1) / 2)
            else:
                break
        else:
            for existing in boxes:
                if (existing[0] == band[0] and existing[2] == band[2]
                        and existing[1] <= band[3] and band[1] <= existing[3]):
                    existing[1] = min(existing[1], band[1])
                    existing[3] = max(existing[3], band[3])
                    break
            else:
                boxes.append(band)
    return boxes


def boundary_intersects(boundary, number, box):
    if boundary and "page_boxes" in boundary:
        import pymupdf as fitz
        return any(fitz.Rect(box).intersects(fitz.Rect(area)) for area in reference_boxes(boundary, number))
    if not boundary or number < boundary["page"]:
        return False
    if number > boundary["page"]:
        return True
    import pymupdf as fitz
    return any(fitz.Rect(box).intersects(fitz.Rect(area)) for area in boundary["boxes"])


def filter_layout_paragraphs(page, boundary, retain=None):
    """Exclude source tail before any engine or bibliography requests."""
    if not boundary or page.page_number < boundary["page"]:
        return
    if page.page_number > boundary["page"] and "page_boxes" not in boundary:
        page.pdf_paragraph[:] = []
        return
    height = page.cropbox.box.y2
    boxes = boundary.get('pdf_boxes',{}).get(str(page.page_number)) or [(x0, height-y1, x1, height-y0) for x0,y0,x1,y1 in reference_boxes(boundary, page.page_number)]
    keep = []
    for paragraph in page.pdf_paragraph:
        if not (paragraph.unicode or "").strip():
            from linguafloat.document_scientific import composition_chars
            parts = paragraph.pdf_paragraph_composition
            if (not any((c.char_unicode or "").strip() for part in parts for c in composition_chars(part))
                    and not any(part.pdf_formula and (part.pdf_formula.pdf_curve or part.pdf_formula.pdf_form)
                                for part in parts)):
                # A 32pt decorative bullet can leave a whitespace-only gap
                # paragraph. It contains no text/ink to fail or restore.
                continue
        box = paragraph.box
        if box is None:
            raise DocumentError(f"第 {page.page_number + 1} 页段落缺少坐标，无法安全判断参考文献边界。")
        overlaps = [a for a in boxes if box.x < a[2] and box.x2 > a[0] and box.y < a[3] and box.y2 > a[1]]
        if overlaps:
            if is_heading(paragraph.unicode or ""):
                continue
            # Fonts include ascender/descender padding. A sliver touching the
            # next heading is not a crossing if every source glyph is outside.
            if all(min(box.y2,a[3])-max(box.y,a[1]) <= 1.5 for a in overlaps):
                from linguafloat.document_scientific import composition_chars
                parts=getattr(paragraph,'pdf_paragraph_composition',())
                glyphs=[c for p in parts for c in composition_chars(p) if (c.char_unicode or '').strip()]
                compact=lambda s: ''.join(s.split())
                if (glyphs and not any(p.pdf_formula for p in parts) and
                        compact(''.join(c.char_unicode for c in glyphs))==compact(paragraph.unicode or '') and
                        all(c.box and all(not (a[0] <= (c.box.x+c.box.x2)/2 <= a[2] and
                            a[1] <= (c.box.y+c.box.y2)/2 <= a[3]) for a in overlaps) for c in glyphs)):
                    keep.append(paragraph)
                    continue
            if not any(box.x >= a[0]-2 and box.x2 <= a[2]+2 and box.y >= a[1]-4 and box.y2 <= a[3]+4 for a in overlaps):
                # Single-line running headers/footers in the top/bottom page margin
                # overlapping publisher furniture are page furniture, not body prose.
                pub_raw = boundary.get("publisher_boxes", {}).get(str(page.page_number), [])
                pub_pdf = [(x0, height - y1, x1, height - y0) for x0, y0, x1, y1 in pub_raw]
                is_margin_line = (box.y2 - box.y <= 14 and (box.y2 <= 50 or box.y >= height - 50))
                is_folio_line = (
                    box.y2 - box.y <= 14
                    and (box.y2 <= 68 or box.y >= height - 68)
                    and bool(FOLIO.fullmatch((paragraph.unicode or '').strip()))
                )
                if is_folio_line or (is_margin_line and any(box.x < a[2] and box.x2 > a[0] and box.y < a[3] and box.y2 > a[1] for a in pub_pdf)):
                    continue
                error = DocumentError(f"第 {page.page_number + 1} 页参考文献边界穿过正文段落；该段保留原文，需核对。")
                if retain is None:
                    raise error
                retain(paragraph, error, "参考文献边界")
        else:
            keep.append(paragraph)
    page.pdf_paragraph[:] = keep


def _unrotated_reference_frame(page):
    media = page.mediabox
    return not page.rotation and (media.tl == (0, 0) or
        (media.width, media.height) == (page.rect.width, page.rect.height))


def retain_pdf_tail(target, source, boundary, *, offset=(0, 0)):
    """Clip the translated prefix and original tail without destructive redaction."""
    import pymupdf as fitz
    cropped = bool(source.cropbox.x0 or source.cropbox.y0)
    if (not _unrotated_reference_frame(source) or cropped and
            (target.rotation or offset != (0, 0) or target.rect != source.rect)):
        raise DocumentError("参考文献回填遇到未验证的旋转/裁剪坐标，已停止保存。")
    # Column tails can cut through a centred running page number. Splitting a
    # glyph between two projections duplicates its searchable text and changes
    # antialiasing at the seam. Move only intersecting source-glyph boundaries,
    # keeping the original character intact rather than repainting two halves.
    glyphs = []
    for block in source.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            chars = [c for span in line["spans"] for c in span["chars"] if c["c"].strip()]
            text = "".join(c["c"] for c in chars)
            # A running page number is one logical item, not separate clipped
            # digits on either side of the column gutter.
            box = fitz.Rect(line["bbox"])
            printed = "".join(c["c"] for span in line["spans"] for c in span["chars"]).strip()
            if (FOLIO.fullmatch(printed)
                    and (box.y1 <= max(68, source.rect.height * .06) or box.y0 >= source.rect.height - max(68, source.rect.height * .06))):
                glyphs.append(box)
            elif abs(line["dir"][1]) > .9 and (box.x0 >= source.rect.width*.9 or box.x1 <= source.rect.width*.1):
                glyphs.append(box)  # 页边竖排的下载水印整行保留，不留半截
            else:
                glyphs.extend(fitz.Rect(c["bbox"]) for c in chars)

    def subtract(rectangles, area):
        result = []
        for box in rectangles:
            overlap = box & area
            if overlap.is_empty:
                result.append(box)
            else:
                result.extend(r for r in (
                    fitz.Rect(box.x0, box.y0, box.x1, overlap.y0),
                    fitz.Rect(box.x0, overlap.y1, box.x1, box.y1),
                    fitz.Rect(box.x0, overlap.y0, overlap.x0, overlap.y1),
                    fitz.Rect(overlap.x1, overlap.y0, box.x1, overlap.y1)) if not r.is_empty)
        return result

    areas = [fitz.Rect(area) & source.rect for area in boundary["boxes"]]
    # Add cut glyphs individually, without growing a whole column or cascading
    # through neighboring line bboxes.
    areas += [glyph & source.rect for glyph in glyphs if not any(a.contains(glyph) for a in areas)
              and any((overlap := a & glyph).width > .01 and overlap.height > .01 for a in areas)]
    areas = [a for a in areas if not a.is_empty]
    if not areas:
        return
    shift = (*offset, *offset)
    placed = [area + shift for area in areas]
    destination = source.rect + shift if offset != (0, 0) else target.rect
    if not target.rect.contains(destination):
        raise DocumentError('参考文献回填区域超出译文面。')
    prefix = [source.rect]
    for area in areas:
        prefix = subtract(prefix, area)

    def rectangle(box):
        r = box * ~target.transformation_matrix
        return f"{r.x0:.8f} {r.y0:.8f} {r.width:.8f} {r.height:.8f} re\n".encode("ascii")

    def project(page, erased, path, dest):
        with fitz.open() as clean:
            clean.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
            if page.parent is source.parent:
                from linguafloat.document_running_header import preserve_tagged_hyphens
                preserve_tagged_hyphens(page,clean[0])
            from linguafloat.document_publisher_footer import _explicit_text_matrices
            if erased and not _explicit_text_matrices(clean[0]):
                raise DocumentError('参考文献文字恢复遇到未验证的内联图像流；已停止保存。')
            for box in erased:
                clean[0].add_redact_annot(box, fill=False, cross_out=False)
            if erased:
                # Remove searchable text behind the final clip. Leave original
                # vectors and images intact; the compound clip owns their paint.
                clean[0].apply_redactions(images=0, graphics=0, text=0)
            if clean[0].get_contents():
                target.show_pdf_page(dest, clean, 0)
                xref = target.get_contents()[-1]
                target.parent.update_stream(xref, b"q\n" + path + target.parent.xref_stream(xref) + b"\nQ")

    with fitz.open(stream=target.parent.tobytes(), filetype="pdf") as rendered:
        # Existing streams may be shared by every sheet of a bilingual PDF.
        # Detach this page instead of mutating the shared objects.
        xref = target.parent.get_new_xref()
        target.parent.update_object(xref, '<<>>')
        target.parent.update_stream(xref, b'')
        target.set_contents(xref)
        paths = [rectangle(area) for area in placed]
        outer = rectangle(target.rect)
        project(rendered[target.number], placed, b"".join(outer + path + b"W* n\n" for path in paths), target.rect)
        project(source, prefix, b"".join(paths) + b"W n\n", destination)
    # The same-coordinate projection replaces the anchors as well as the ink.
    # Keep adjacent actions and do not move internal destinations between PDFs.
    from linguafloat.document_masthead import external_web_uri
    for item in target.get_links():
        box = fitz.Rect(item['from'])
        if external_web_uri(target, item) and any(a.contains((box.tl+box.br)*.5) for a in placed):
            target.delete_link(item)
    for item in source.get_links():
        box = fitz.Rect(item['from'])
        # 与上面的删除用同一判据，压在分界线上的链接不会只删不补。
        if any(a.contains((box.tl+box.br)*.5) for a in areas) and (uri := external_web_uri(source, item)):
            target.insert_link(dict(kind=fitz.LINK_URI, uri=uri, **{'from': box+shift}))


def require_boundary(boundary, kind):
    if boundary is None:
        raise DocumentError(f"已启用‘参考文献及后续内容不翻译’，但无法在{kind}中可靠确认正文参考文献标题和连续条目。未发送翻译请求；请检查章节结构或关闭此选项。")
    return boundary


def headed_numbered_columns(page, lines=None):
    """Identify a terminal bibliography whose second column starts above its title."""
    import pymupdf as fitz

    if page.rotation or page.cropbox.tl != fitz.Point(0, 0) or page.number != len(page.parent)-1:
        return None
    lines = _digital_lines(page) if lines is None else lines
    width, height = page.rect.width, page.rect.height
    mid = width / 2
    heads = [r for r in lines if is_heading(r['text']) and r['horizontal'] and r['bold']
             and r['box'][2] < mid and height*.08 < r['box'][1] < height*.9]
    if len(heads) != 1:
        return None
    head = heads[0]
    columns, numbers, tops = [], [], []
    for side in (0, 1):
        rows = sorted((r for r in lines if int(r['box'][0] >= mid) == side
                       and r['horizontal'] and r['box'][1] < height*.93
                       and (side or r['box'][1] > head['box'][3])), key=lambda r: r['box'][1])
        first = next((i for i, row in enumerate(rows) if NUMBER.match(row['text'])), None)
        if first is None or (not side and first):
            return None
        body = rows[first:]
        tops.append(body[0]['box'][1])
        entries = []
        for row in body:
            box = row['box']
            if (not side and box[2] > mid+1) or abs(row['size']-body[0]['size']) > 1.5:
                return None
            if match := NUMBER.match(row['text']):
                numbers.append(int(next(g for g in match.groups() if g)))
                entries.append(LABEL.sub('', row['text'], count=1))
            elif entries and box[0] > body[0]['box'][0]+2:
                entries[-1] += ' ' + row['text']
            else:
                return None
        if len(entries) < 3 or not all(_bibliographic_entry(entry) for entry in entries):
            return None
        top = (tops[-1] if side else head['box'][1]) - 2
        columns.append([mid if side else 0, top, width if side else mid, height])
    if tops[1] >= head['box'][1]-3 or numbers != list(range(1, len(numbers)+1)):
        return None
    # A full-width band or unrelated heading crossing the gutter is not a column tail.
    if any(r['box'][0] < mid-1 < r['box'][2] and r['box'][3] > min(b[1] for b in columns)
           and not r['text'].strip().isdigit() for r in lines):
        return None
    number = page.number
    return dict(page=number, y=head['box'][1], title=head['text'], scanned=False, column='both',
                boxes=columns, page_boxes={str(number): columns}, whole_pages=[], uncertain_pages=[],
                evidence='headed-terminal-numbered-columns', policy='bibliography-only-v3')


_SCAN_REF_CUE = re.compile(
    r"^(?:[IVXLCDM\d]+[.)]?\s*)?"
    r"(?:r\s*e\s*f\s*e\s*r\s*e\s*n\s*c\s*e\s*s|references(?:\s+and\s+notes)?|notes\s+and\s+references"
    r"|bibliography|literature\s+cited|works\s+cited|cited\s+literature|参考\s*文献|引用\s*文献)"
    r"[\s:.\-—]*$",
    re.I,
)
_OCR_CONFUSABLES = str.maketrans({
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "6": "g", "8": "b", "|": "i", "!": "i",
})
_SCAN_SECTION_PREFIX = re.compile(r"^(?:[IVXLCDM\d]+[.)]?\s+)")
_SCAN_HEADING_TARGETS = ("references", "bibliography", "workscited", "literaturecited")
_SCAN_TAIL_YEAR_LINE = re.compile(r"(?:\(\s*(?:19|20)\d{2}[a-z]?\s*\)|,\s*(?:19|20)\d{2}[a-z]?[,.\s])")


def _bounded_edit_distance(a: str, b: str, limit: int = 2) -> int:
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i] + [limit + 1] * len(b)
        row_min = i
        lo = max(1, i - limit)
        hi = min(len(b), i + limit)
        for j in range(lo, hi + 1):
            cost = 0 if ca == b[j - 1] else 1
            val = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
            curr[j] = val
            if val < row_min:
                row_min = val
        if row_min > limit:
            return limit + 1
        prev = curr
    return prev[-1]


_SCAN_PROSE_LEADERS = frozenset({
    "a", "an", "the", "and", "or", "of", "in", "to", "for", "with", "by", "from", "as", "set", "this", "that",
})


def _has_scan_reference_cue(text):
    if not text or not text.strip():
        return False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or len(line) > 64:
            continue
        if is_heading(line) or _SCAN_REF_CUE.fullmatch(line):
            return True
        words = line.split()
        if len(line) <= 42 and len(words) <= 4:
            if words[0].lower().strip("([\"'") in _SCAN_PROSE_LEADERS:
                continue
            stripped = _SCAN_SECTION_PREFIX.sub("", line).lower().translate(_OCR_CONFUSABLES)
            compact = re.sub(r"[^a-z]", "", stripped)
            if 7 <= len(compact) <= 20 and compact != "reference":
                if any(_bounded_edit_distance(compact, target, 2) <= 2 for target in _SCAN_HEADING_TARGETS):
                    return True
    return False


def _has_scan_citation_density(text, *, min_lines: int = 6) -> bool:
    if not text or not text.strip():
        return False
    hits = 0
    for raw in text.splitlines():
        if _SCAN_TAIL_YEAR_LINE.search(raw):
            hits += 1
            if hits >= min_lines:
                return True
    return False


def _reference_ocr(ocr, page, total, emit, *, continuation=False):
    number = page.number + 1
    action = "核对参考文献续页" if continuation else "查找参考文献标题"
    emit(dict(type="progress", stage="解析中", page=number, value=None,
              message=f"扫描页 OCR · {action} · 第 {number}/{total} 页"))
    return ocr.recognize(page, positioned=True)


def _single_right_anchor_continues(source, number, anchor):
    """Confirm a lone bottom-right numbered reference continues on the next page."""
    if re.match(r"^\s*\(\d+\)", anchor["text"]):
        return False
    first_num = _reference_number(anchor)
    if first_num is None or number + 1 >= len(source):
        return False
    next_page = source[number + 1]
    if not _unrotated_reference_frame(next_page):
        return False
    next_lines = _digital_lines(next_page)
    if not next_lines:
        return False
    margin = [r for r in next_lines if _is_repeated_margin_line(source, number + 1, r)]
    col_lines = [r for r in next_lines if r not in margin]
    split = _reference_column_split(col_lines, next_page)
    col_lines.sort(key=lambda r: (split is not None and r["box"][0] >= split, r["box"][1], r["box"][0]))
    col_lines = _join_numbered_publication_lines(col_lines, split)
    cite_lines = _citation_lines(_citation_rows_without_folio(col_lines, next_page))
    if _numbered_citation_evidence(cite_lines, start=first_num + 1, count=2):
        return True
    if (_numbered_citation_evidence(cite_lines, start=first_num + 1, count=1)
            and any(AFTER_REFERENCES.match(r["text"].strip()) for r in col_lines)):
        return True
    return False


def _box_after_end_marker(box, end_marker):
    split = end_marker.get("split_x")
    col = end_marker.get("column")
    ey = end_marker["y"]
    if split is None or col == "full":
        return box[1] >= ey - 1
    if col == "right":
        return box[0] >= split - 2 and box[1] >= ey - 1
    return box[0] >= split - 2 or box[1] >= ey - 1


def _pdf_start(source, control, emit):
    """Return the first credible heading's page and top coordinate."""
    return _pdf_start_from(source, control, emit)


def _pdf_start_from(source, control, emit, *, start_page=0, after_end=None, headed_only=False):
    """Locate a credible References heading starting at or after start_page."""
    from linguafloat.document_pdf import DocumentOcr, has_scanned_text_layer, needs_page_ocr

    ocr = DocumentOcr()
    ocr.emit = emit
    layout_model = None
    def predict(page, number):
        nonlocal layout_model
        import numpy as np
        import pymupdf as fitz
        if layout_model is None:
            from babeldoc.docvision.doclayout import OnnxModel
            layout_model = OnnxModel.from_pretrained()
        control.checkpoint()
        emit(dict(type="progress", stage="解析中", value=None,
                  message=f"核对第 {number + 1} 页参考文献章节边界"))
        pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), colorspace=fitz.csRGB, alpha=False)
        rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
        return layout_model.predict(rgb[:, :, ::-1].copy(), imgsz=1024)[0]

    skipped_scan_tail = []
    tail_floor = int(len(source) * 0.65) if len(source) >= 6 else len(source)

    def _inspect_page(number, page, *, force_ocr=False):
        control.checkpoint()
        cropped = bool(page.cropbox.x0 or page.cropbox.y0)
        if not _unrotated_reference_frame(page):
            return None
        if cropped and not headed_only:
            from linguafloat.document_source_fidelity import cropped_bibliography
            verified=cropped_bibliography(page)
            if verified:return verified
        import pymupdf as _f
        tp = page.get_textpage(flags=_f.TEXTFLAGS_DICT & ~_f.TEXT_PRESERVE_IMAGES)
        text = page.get_text("text", textpage=tp)
        has_hidden = has_scanned_text_layer(page)
        scanned = has_hidden or needs_page_ocr(page, text)
        if cropped and scanned:
            return None
        if scanned:
            # Searchable scans already carry a hidden OCR layer; avoid running
            # full-page RapidOCR on dozens of body pages that contain no
            # reference-heading cue. Candidate pages are still verified via OCR.
            if not force_ocr and has_hidden and text.strip() and not _has_scan_reference_cue(text):
                if not headed_only and number >= tail_floor and _has_scan_citation_density(text):
                    skipped_scan_tail.append((number, page))
                return None
            lines = _reference_ocr(ocr, page, len(source), emit)
        else:
            lines = _digital_lines(page, textpage=tp)
        lines.sort(key=lambda line: (line["box"][1], line["box"][0]))
        if any(re.fullmatch(r"(?:table of )?contents|目录|目\s+录", row["text"].strip(), re.I)
               and row["box"][1] < page.rect.height * .25 for row in lines):
            return None
        if sum(bool(re.search(r"(?:\.{3,}|…{2,}|·{3,})\s*\d+\s*$", row["text"])) for row in lines) >= 2:
            return None  # Contents pages can contain a References entry.
        if not headed_only and not scanned and (columns := headed_numbered_columns(page, lines)):
            return columns
        for line in lines:
            if not is_heading(line["text"]):
                continue
            if after_end is not None and number == start_page and not _box_after_end_marker(line["box"], after_end):
                continue
            if scanned and (line.get("confidence", 0) < .95 or not line.get("horizontal", False)):
                continue
            if not scanned:
                import pymupdf as fitz
                if any(fitz.Rect(image["bbox"]).contains(fitz.Rect(line["box"])) for image in page.get_image_info()):
                    continue  # Image labels are not document chapter headings.
            top = line["box"][1]
            if top < page.rect.height * .025 or top > page.rect.height * .94:
                continue  # Running headers and footers are not chapter headings.
            if not scanned and top < page.rect.height * .12:
                repeated_header = False
                for adjacent in (number - 1, number + 1):
                    if not 0 <= adjacent < len(source):
                        continue
                    import pymupdf as _f
                    _flags = _f.TEXTFLAGS_DICT & ~_f.TEXT_PRESERVE_IMAGES
                    repeated_header |= any(
                        is_heading("".join(span["text"] for span in other["spans"]))
                        and abs(other["bbox"][1] - top) < 3
                        for block in source[adjacent].get_text("dict", flags=_flags)["blocks"] if "lines" in block
                        for other in block["lines"])
                if repeated_header:
                    continue
            middle = (_reference_column_split(lines, page) if not scanned else None) or (page.rect.width / 2)
            following_rows = [r for r in lines if r["box"][1] > top + 2
                              and (line["box"][0] < middle < line["box"][2]
                                   or (r["box"][0] >= middle) == (line["box"][0] >= middle))]
            author_citations = _author_year_citations(following_rows) if not scanned else _scanned_bibliographic_rows(following_rows)
            evidence_rows = following_rows if scanned else _join_numbered_publication_lines(following_rows, None)
            following = _citation_lines(evidence_rows if scanned else _citation_rows_without_folio(evidence_rows, page))
            numbered = _numbered_citation_evidence(following)
            # Only use the next page or column to complete an evidenced start.
            if not numbered and top > page.rect.height * .7 and _numbered_citation_evidence(following, count=1):
                if number + 1 < len(source):
                    numbered = _numbered_citation_evidence(following + source[number + 1].get_text('text').splitlines()[:70])
                if not numbered and line['box'][2] < middle:
                    other = [r for r in lines if r['box'][0] >= middle]
                    numbered = _numbered_citation_evidence(following + _citation_lines(other))
            if cropped and not numbered:
                continue
            joined_top=None
            if (not scanned and not numbered and len(author_citations)<2 and line['box'][2]<middle
                    and top>page.rect.height*.75):
                tail=sorted(following_rows,key=lambda r:r['box'][1]); right=sorted((r for r in lines if r['box'][0]>=middle),key=lambda r:r['box'][1]); cites=_author_year_citations(right)
                if tail and len(cites)>=2:
                    first=tail[0]; prefix=[r for r in right if r['box'][1]<cites[0]['box'][1] and not r['text'].strip().isdigit()]; joined=' '.join(r['text'].strip() for r in prefix)
                    # A flush-left publisher style may wrap the year to the
                    # second line, then carry the unfinished article title to
                    # the next column. Require the two halves, journal/pages,
                    # and several independent following citations together.
                    if (len(tail)==2 and len(prefix)==2 and len(cites)>=3
                            and AUTHOR.match(first['text'].strip())
                            and re.match(r'^\s*\((?:19|20)\d{2}[a-z]?\)\.\s+\S',tail[1]['text'])
                            and tail[1]['text'].rstrip()[-1:].islower() and prefix[0]['text'].lstrip()[:1].islower()
                            and re.fullmatch(r'[A-Z][\w &.,\-]+\s+\d+(?:\(\d+\))?,\s*\d+[-–]\d+\.',prefix[1]['text'].strip())
                            and _bibliographic_entry(' '.join(r['text'] for r in tail+prefix))
                            and abs(tail[1]['box'][0]-first['box'][0])<1
                            and all(abs(r['box'][0]-cites[0]['box'][0])<1 for r in prefix)
                            and all(r['horizontal'] and abs(r['size']-first['size'])<.3 for r in tail+prefix+[cites[0]])
                            and all(0<b['box'][1]-a['box'][1]<2.1*first['size'] for a,b in
                                    [(tail[0],tail[1]),(prefix[0],prefix[1]),(prefix[1],cites[0])])):
                        author_citations=[first];joined_top=prefix[0]['box'][1]
                    if (len(tail)<=4 and len(prefix) in (1,2,3) and AUTHOR.match(first['text'].strip())
                            and re.search(r'\((?:19|20)\d{2}\)',first['text']) and _bibliographic_entry(' '.join(r['text'] for r in tail)+' '+joined)
                            and re.fullmatch(r'[A-Z][\w &.,\-]+,\s*\d+(?:\(\d+\))?,\s*\d+[e–\-]\d+\.?',joined)
                            and all(r['horizontal'] and abs(r['size']-first['size'])<1 and r['box'][0]>cites[0]['box'][0]+3 for r in prefix)
                            and all(0<=b['box'][1]-a['box'][1]<2*first['size'] for a,b in zip(prefix,prefix[1:]+[cites[0]]))):
                        author_citations=[first];joined_top=prefix[0]['box'][1]
                    # APS / RMP style where a bottom-left "References" heading has 1 complete
                    # entry at the bottom of the left column and >=3 confirmed entries in the right column.
                    if (joined_top is None and len(author_citations) == 1 and len(cites) >= 3
                            and _bibliographic_entry(' '.join(r['text'] for r in tail))):
                        joined_top = prefix[0]['box'][1] if prefix else cites[0]['box'][1]
            if not numbered and len(author_citations) < 2 and joined_top is None:
                continue
            # A title and numbered labels can occur inside a scientific figure.
            # Validate candidates against the installed local layout detector.
            import pymupdf as fitz
            prediction = predict(page, number)
            center = (fitz.Rect(line["box"]).tl + fitz.Rect(line["box"]).br) / 2
            if any(prediction.names[int(item.cls)] in {"figure", "table", "abandon"}
                   and float(item.conf) >= .6 and fitz.Rect([float(v)/2 for v in item.xyxy]).contains(center)
                   for item in prediction.boxes):
                continue
            # A single horizontal cut cannot preserve reading order when a
            # column contains pre-heading body text below the cut.
            # A repeated author/journal header is not another body column.
            # Keep unconfirmed margin text and all scanned text conservative.
            column_lines = lines if scanned else [
                row for row in lines if not _is_repeated_margin_line(source, number, row)]
            left, right = line["box"][0], line["box"][2]
            anchors = [row for row in column_lines if row["box"][1] > top + 2
                       and (NUMBER.match(row["text"]) or row in author_citations)]
            right_anchors = [row for row in anchors if row["box"][0] >= middle]
            left_body = [row for row in column_lines if row["box"][1] > top + 2 and
                         row["box"][2] < middle and len(row["text"].strip()) > 15]
            uncertain = False
            if not numbered and right < middle and any(r["box"][0] >= middle for r in column_lines):
                split = _reference_column_split(column_lines, page)
                if split is None:
                    continue
                right_top = joined_top if joined_top is not None else _author_year_right_top(column_lines, split, author_citations, scanned=scanned)
                column = "both" if right_top is not None else "left"
                boxes = [[0, top, split, page.rect.height]]
                if right_top is not None:
                    boxes.append([split, right_top, page.rect.width, page.rect.height])
            elif left >= middle and left_body and (
                len(right_anchors) >= 2
                or (len(right_anchors) == 1 and numbered
                    and _single_right_anchor_continues(source, number, right_anchors[0]))
            ):
                column = "right"
                left_edge = max(row["box"][2] for row in left_body)
                right_edge = min(row["box"][0] for row in right_anchors)
                if right_edge <= left_edge:
                    uncertain = True
                    boxes = [[0, 0, page.rect.width, page.rect.height]]
                else:
                    boxes = [[(left_edge+right_edge)/2, top, page.rect.width, page.rect.height]]
            elif any(row["box"][0] > middle and row["box"][1] < top - 2
                     and len(re.findall(r"[A-Za-z]{2,}|[\u4e00-\u9fff]", row["text"])) >= 3
                     and row["box"][2] - row["box"][0] > page.rect.width * .12 for row in column_lines):
                # A genuine second column requires geometric and citation order
                # evidence; otherwise keep this page visibly marked for review.
                left_refs = [r for r in anchors if r["box"][2] < page.rect.width * .5
                             and _reference_number(r) is not None]
                right_refs = [r for r in column_lines if r["box"][0] > page.rect.width * .5 and NUMBER.match(r["text"])]
                values = lambda rs: [_reference_number(r) for r in rs]
                right_rows = [r for r in column_lines if r["box"][0] >= middle]
                if (left_refs and right_refs and min(values(right_refs)) == max(values(left_refs)) + 1
                        and _numbered_citation_evidence(_citation_lines(right_rows), count=min(2, len(right_refs)))):
                    split = (max(r["box"][2] for r in left_refs) + min(r["box"][0] for r in right_refs)) / 2
                    boxes = [[0, top, split, page.rect.height], [split, min(r["box"][1] for r in right_refs), page.rect.width, page.rect.height]]
                    column = "both"
                else:
                    column, uncertain = "full", True
                    boxes = [[0, 0, page.rect.width, page.rect.height]]
            else:
                column = "full"
                boxes = [[0, top, page.rect.width, page.rect.height]]
            if not numbered and uncertain:
                # The new author-year route must not promote an ambiguous
                # column boundary into protection of unrelated page content.
                continue
            boundary = dict(page=number, y=float(top), title=line["text"].strip(), scanned=scanned,
                            column=column, boxes=boxes, uncertain_pages=[number] if uncertain else [])
            if not numbered:
                boundary["evidence"] = "headed-author-year-citations"
            return boundary
        if not headed_only and not scanned and not cropped:
            entries = _untitled_candidate(lines, number, len(source), page)
            if entries:
                boundary = _untitled_boundary(page, number, entries, predict(page, number))
                if boundary:
                    return boundary
            middle = (_reference_column_split(lines, page) if not scanned else None) or (page.rect.width / 2)
            candidate_rows = [r for r in lines if not (r['box'][0] < middle < r['box'][2]
                              and _is_repeated_margin_line(source, number, r))]

            def following():
                if number + 1 >= len(source) or not _unrotated_reference_frame(source[number + 1]):
                    return [], None
                rows = _digital_lines(source[number + 1])
                return [r for r in rows if r["horizontal"]
                        and not _is_repeated_margin_line(source, number + 1, r)], source[number + 1]

            candidate = _untitled_numbered_candidate(candidate_rows, page, following)
            if candidate:
                boundary = _untitled_numbered_boundary(page, number, candidate, predict(page, number))
                if boundary:
                    return boundary
        return None

    for number in range(start_page, len(source)):
        found = _inspect_page(number, source[number], force_ocr=False)
        if found is not None:
            return found
    # Fallback for severely degraded hidden OCR layers where the heading word
    # itself was mangled or dropped: verify high-citation-density tail pages via OCR.
    if not headed_only:
        for number, page in skipped_scan_tail:
            found = _inspect_page(number, page, force_ocr=True)
            if found is not None:
                return found
    return None


def reference_boxes(boundary, number):
    """Page-local bibliography rectangles; legacy snapshots keep their old meaning."""
    if not boundary:
        return []
    if "page_boxes" in boundary:
        return (boundary.get("publisher_boxes", {}).get(str(number), [])
                + boundary["page_boxes"].get(str(number), []))
    return boundary["boxes"] if number == boundary["page"] else []


def reference_page_only(boundary, number):
    if not boundary:
        return False
    if "page_boxes" in boundary:
        return number in boundary.get("whole_pages", [])
    return number > boundary["page"]


def reference_after_end(boundary, number, box):
    if not boundary:
        return False
    ends = [sec["end"] for sec in boundary.get("sections", []) if sec.get("end")]
    if not ends and boundary.get("end"):
        ends = [boundary["end"]]
    matched = False
    for end in ends:
        if end.get("page") != number:
            continue
        split = end.get("split_x")
        if split is None or end.get("column") == "full":
            hit = box[1] >= end["y"]
        elif end.get("column") == "right":
            hit = box[0] >= split and box[1] >= end["y"]
        else:
            hit = box[0] >= split or box[1] >= end["y"]
        if hit:
            matched = True
            break
    if not matched:
        return False
    # Never report a box as "after end" if it belongs to a subsequent References section.
    import pymupdf as fitz
    return not any(fitz.Rect(box).intersects(fitz.Rect(area)) for area in reference_boxes(boundary, number))


AFTER_REFERENCES = re.compile(
    r"^(?:(?:\d+(?:\.\d+)*|[IVXLCDM]+)[.\s]+)?"
    r"(?:appendi(?:x|ces)\b|supplement(?:ary|al)?(?:\s+information|\s+materials?)?\b|supporting information\b|"
    r"acknowledg(?:e)?ments?\b|author contributions\b|data availability\b|"
    r"publisher['’]s\s+note\s*[:.]?$|methods\b|materials and methods\b|"
    r"conflicts? of interest\b|附录|补充材料|致谢|作者贡献|数据可用性)", re.I)


def _reference_column_split(lines, page, boundary=None, number=None):
    if boundary and number == boundary["page"]:
        if boundary.get("column") == "right":
            return boundary["boxes"][0][0] or None
        if boundary.get("column") in {"both", "left"}:
            return boundary["boxes"][0][2]
    # A centered page number or "Page X of Y" footer spans the gutter but is not a body column.
    lines = [r for r in lines if not (
        r.get("horizontal", False)
        and re.fullmatch(r"(?:page\s*)?\d+(?:\s*(?:of|/)\s*\d+)?", r["text"].strip(), re.I)
        and (r["box"][3] <= page.rect.height * .06 or r["box"][1] >= page.rect.height * .94)
    )]
    body_lines = [r for r in lines if r.get("horizontal", False) and len(r["text"].strip()) > 15
                  and page.rect.height * .06 < r["box"][1] and r["box"][3] < page.rect.height * .94]
    candidates = [page.rect.width / 2]
    if body_lines:
        content_mid = (min(r["box"][0] for r in body_lines) + max(r["box"][2] for r in body_lines)) / 2
        if abs(content_mid - candidates[0]) > 10:
            candidates.append(content_mid)
    for middle in candidates:
        left = [r for r in lines if r["box"][2] < middle and len(r["text"].strip()) > 15]
        right = [r for r in lines if r["box"][0] > middle and len(r["text"].strip()) > 15]
        if len(left) < 2 or len(right) < 2:
            continue
        if (max(min(r["box"][1] for r in left), min(r["box"][1] for r in right)) >= min(
                max(r["box"][3] for r in left), max(r["box"][3] for r in right))
                and not all(sum(_reference_number(r) is not None for r in column) >= 2
                            for column in (left, right))):
            continue
        split = (max(r["box"][2] for r in left) + min(r["box"][0] for r in right)) / 2
        top = min(r["box"][1] for r in left + right)
        if any(r["box"][0] < split < r["box"][2] and r["box"][1] >= top
               and page.rect.height * .06 < r["box"][1] and r["box"][3] < page.rect.height * .94
               and not (r["box"][1] > page.rect.height * .85
                        and re.search(r"©|published by|creative commons|all rights reserved|attribution license", r["text"], re.I))
               for r in lines):
            continue
        return split
    return None


def _reference_section_end(row, lines, page, split, scanned):
    text = _section_text(row["text"])
    if (not AFTER_REFERENCES.match(text) or len(text) >= 130
            or row.get("citation_number") is not None or re.match(r"\s*\[\d+\]", text)):
        return False
    if scanned and (row.get("confidence", 0) < .95 or not row.get("horizontal", False)):
        return False
    x0, y0, x1, y1 = row["box"]
    previous = [r for r in lines if r is not row and r["box"][1] < y0 - 1
                and r["box"][3] > page.rect.height * .06
                and (split is None or (r["box"][0] >= split) == (x0 >= split))]
    # A wrapped cited title may start with "Supplementary" or "Appendix".
    # Require an independent heading: page/column start, emphasis, or blank space.
    if not previous:
        following = sorted([r for r in lines if r["box"][1] >= y0
                            and (split is None or (r["box"][0] >= split) == (x0 >= split))],
                           key=lambda r: (r["box"][1], r["box"][0]))
        anchors = [r for r in following if _reference_number(r) is not None]
        if anchors and not row.get("bold"):
            anchor = anchors[0]
            leading = [r for r in following if r["box"][1] < anchor["box"][1]]
            size = row.get("size", (y1 - y0) * .7)
            if (x0 - anchor["box"][0] > max(3, size * .7)
                    and leading and all(r.get("horizontal") and abs(r["box"][0] - x0) <= 3
                                        and abs(r.get("size", size) - size) <= size * .2
                                        and (not scanned or r.get("confidence", 0) >= .95) for r in leading)
                    and all(b["box"][1] - a["box"][3] <= max(8, size)
                            for a, b in zip(leading, leading[1:]))
                    and _bibliographic_publication(" ".join(r["text"] for r in leading))):
                return False  # A dated hanging citation continues across the page/column break.
        return True
    closest = max(previous, key=lambda r: r["box"][3])
    anchors = [r for r in previous if _reference_number(r) is not None]
    if anchors:
        anchor = max(anchors, key=lambda r: r["box"][1])
        label = row.get('leading_label', '')
        if (not scanned and abs(x0 - anchor['box'][0]) <= 3 and AFTER_REFERENCES.fullmatch(label)
                and y0 > closest['box'][3] and _numbered_citation_evidence(
                    _citation_lines(sorted((r for r in previous if r['box'][1] >= anchor['box'][1]),
                                           key=lambda r: r['box'][1])), count=1)):
            return True
        if (x0 - anchor["box"][0] > max(3, row.get("size", 0) * .7)
                and y0 - closest["box"][3] <= max(8, (y1 - y0) * .9)):
            # An actual section may start at the hanging indent. In that case
            # require a standalone label, a new heading style, and aligned prose.
            if (scanned or not AFTER_REFERENCES.fullmatch(text) or not row.get('bold')
                    or row['size'] < closest['size'] * 1.15
                    or y0 - closest['box'][3] < closest['size'] * .55):
                return False
            following = min((r for r in lines if r['box'][1] >= y1 and abs(r['box'][0] - x0) <= 3),
                            key=lambda r: r['box'][1], default=None)
            return bool(following and not following.get('bold') and len(following['text']) > 25
                        and _reference_number(following) is None
                        and following['box'][1] - y1 <= following['size'] * 2
                        and row['size'] >= following['size'] * 1.15)
    return bool(row.get("bold") and not closest.get("bold")
                or row.get("size", 0) > closest.get("size", float("inf")) * 1.1
                or y0 - closest["box"][3] > max(8, (y1 - y0) * .9))


def _reference_number(row):
    if row.get("citation_number") is not None:
        return row["citation_number"]
    if re.match(r'^\s*10\.\d{4,9}/\S',row['text']):
        return None  # A DOI wrapped onto its own line, not item number 10.
    match = NUMBER.match(row["text"])
    return int(next(g for g in match.groups() if g)) if match else None


def _join_numbered_publication_lines(lines, split):
    """A hanging publication line may begin with a number from the cited title."""
    result, entry = [], []
    column = None
    for row in lines:
        current_column = split is not None and row["box"][0] >= split
        if current_column != column:
            entry = []
            column = current_column
        if _reference_number(row) is not None:
            if (entry and row.get("citation_number") is None and row.get("horizontal")
                    and not AFTER_REFERENCES.match(_section_text(row["text"]))):
                previous = result[-1]
                text = LABEL.sub("", " ".join(r["text"] for r in entry), count=1).strip()
                # A volume at the end of one line can be followed by a flush
                # or outdented parenthesized issue, not a new citation label.
                wrapped_issue = bool(
                    re.search(r"\b(?:18|19|20)\d{2},\s*\d{1,4}\s*$", previous["text"])
                    and re.match(r"^\(\d{1,3}\),\s*(?:No\.\s*)?[A-Za-z]?\d", row["text"]))
                wrapped_range = bool(
                    re.search(r"\b\d+\s*[-\u2013\u2212]\s*$", previous['text'])
                    and re.fullmatch(r"\d+\.(?:\s+\[(?:PubMed|PMC):\s*\d+\])?\s*", row['text'])
                    and _bibliographic_entry(text))
                if ((row["box"][0] - entry[0]["box"][0] > max(3, row["size"] * .7)
                     or wrapped_issue)
                        and (abs(row["box"][0] - previous["box"][0]) <= 3
                             or wrapped_range and previous is entry[0]
                             and row['box'][0]-previous['box'][0] < row['size'] * 3)
                        and 0 <= row["box"][1] - previous["box"][1]
                        and row["box"][1] - previous["box"][3] <= max(8, row["size"])
                        and not AUTHOR.match(LABEL.sub("", row["text"], count=1).strip())
                        and (wrapped_range or not _bibliographic_entry(text)
                             and _bibliographic_entry(text + " " + row["text"]))):
                    result[-1] = dict(previous, text=previous["text"] + " " + row["text"])
                    entry.append(row)
                    continue
            entry = [row]
        elif entry:
            entry.append(row)
        result.append(row)
    return result


def _reference_continues(lines, last_number, split=None, *, author_year=False, page=None, scanned=False):
    numbers = [n for row in lines if (n := _reference_number(row)) is not None]
    # Wrapped DOI suffixes such as "10.1016/..." are not numbered entries in
    # an independently confirmed author-year bibliography.
    if numbers and not author_year:
        texts = _citation_lines(lines)
        if _numbered_citation_evidence(texts, count=min(2, len(numbers))):
            return True
        if last_number is not None and numbers[0] == last_number + 1:
            starts = [i for i, row in enumerate(lines) if _reference_number(row) is not None]
            grouped = []
            for s, e in zip(starts, starts[1:] + [len(lines)]):
                head = lines[s]
                col_right = split if (split is not None and head["box"][0] < split) else float("inf")
                col_left = split if (split is not None and head["box"][0] >= split) else -float("inf")
                parts = [head] + [
                    r for r in lines[s + 1:e]
                    if col_left - 3 <= r["box"][0] < col_right and r["box"][1] >= head["box"][1] - 2
                ]
                grouped.append(" ".join(_citation_lines(parts)))
            if any(_numbered_citation_evidence(grouped[offset:], count=min(2, len(grouped) - offset))
                   for offset in (0, 1) if len(grouped) - offset >= min(2, len(grouped))):
                return True
        if not (last_number is not None and numbers[0] == last_number + 1
                and all(b == a + 1 for a, b in zip(numbers, numbers[1:]))):
            return False
        # A linked institutional publication need not have a personal author or
        # journal date. Confirm its printed destination and the next two papers.
        if page is None or len(numbers) < 3:
            return False
        import pymupdf as fitz
        starts = [i for i, row in enumerate(lines) if _reference_number(row) is not None]
        first = lines[starts[0]:starts[1]]
        if not _numbered_citation_evidence(_citation_lines(lines[starts[1]:]), numbers[1], 2):
            return False
        printed = ''.join(re.sub(r'\s+', '', r['text']) for r in first).rstrip('.,;')
        return any(link.get('kind') == fitz.LINK_URI and (uri := link.get('uri', '')).startswith(('https://', 'http://'))
                   and printed.endswith(uri) and any(fitz.Rect(r['box']).intersects(link['from']) and
                   uri.startswith(r['text'].strip()) for r in first if r['text'].strip()) for link in page.get_links())
    columns = [lines] if split is None else [[r for r in lines if r["box"][0] < split],
                                            [r for r in lines if r["box"][0] >= split]]
    if scanned:
        # OCR lines do not carry font size metadata (size == 0); mirror _pdf_start's
        # high-confidence bibliographic entry gate across populated columns.
        populated = [col for col in columns if len(col) >= 2] or [lines]
        return all(len(_scanned_bibliographic_rows(col)) >= 2 for col in populated)
    return all(len(_author_year_citations(column)) >= 2 for column in columns)


def _citation_wraps_to_next_page(source, number, rows):
    start = rows[0]
    if number + 1 >= len(source) or start['box'][1] < source[number].rect.height * .85:
        return False
    page = source[number + 1]
    if not _unrotated_reference_frame(page):
        return False
    current = _reference_number(start)
    lines = [r for r in _digital_lines(page) if r['horizontal'] and not _is_repeated_margin_line(source, number + 1, r)]
    split = _reference_column_split(lines, page)
    if split is not None:
        lines = [r for r in lines if r['box'][0] < split]
    return _citation_wraps(rows, lines, page.rect.height)


def _citation_wraps(rows, lines, height):
    start = rows[0]
    current = _reference_number(start)
    lines = list(lines)
    lines.sort(key=lambda r: r['box'][1])
    # Drop detached top-margin running header/page-number lines (may share one y band).
    top_run = 0
    while (top_run < len(lines) - 1 and lines[top_run]['box'][3] < height * .08
           and _reference_number(lines[top_run]) is None
           and not AFTER_REFERENCES.match(lines[top_run]['text'])):
        top_run += 1
    if (top_run and len(lines) - top_run >= 2
            and lines[top_run]['box'][1] - max(r['box'][3] for r in lines[:top_run]) > lines[0]['size'] * 2):
        del lines[:top_run]
    anchor = next((i for i, r in enumerate(lines) if _reference_number(r) is not None), None)
    if anchor is None or not 1 <= anchor <= 4 or _reference_number(lines[anchor]) != current + 1:
        return False
    first = lines[anchor]
    prefix = lines[:anchor]
    size = first['size']
    if any(not first['box'][0] + 3 < r['box'][0] < first['box'][0] + size * 4
           or abs(r['size'] - size) > size * .25 or AFTER_REFERENCES.match(r['text']) for r in prefix):
        return False
    if any(not 0 < b['box'][1] - a['box'][1] < size * 2.4 for a, b in zip(prefix, lines[1:])):
        return False
    tail = [r for r in rows if r['box'][1] > start['box'][1]
            and start['box'][0] + 3 < r['box'][0] < start['box'][0] + start['size'] * 4
            and abs(r['size'] - start['size']) < start['size'] * .25]
    return (_numbered_citation_evidence(_citation_lines(lines[anchor:]), start=current + 1, count=2)
            and _numbered_citation_evidence(_citation_lines([start, *tail, *prefix]), start=current, count=1))


def _trace_reference_section(source, control, emit, boundary, ocr):
    """Trace one headed bibliography section from its start until end-of-section."""
    from linguafloat.document_pdf import DocumentOcr, has_scanned_text_layer, needs_page_ocr
    areas, whole, splits, publisher = {}, [], {}, {}
    last_number = None
    for number in range(boundary["page"], len(source)):
        control.checkpoint()
        page = source[number]
        if not _unrotated_reference_frame(page):
            if number == boundary["page"]:
                raise DocumentError(f"第 {number + 1} 页参考文献范围使用未验证的旋转或裁剪坐标。")
            boundary["uncertain_end"] = dict(page=number, reason="rotated-or-cropped-continuation")
            emit({"type": "progress", "stage": "解析中", "value": None,
                  "message": f"第 {number + 1} 页为旋转或裁剪页面，停止向后延续参考文献保护范围。"})
            break
        scanned = has_scanned_text_layer(page) or needs_page_ocr(page, page.get_text("text"))
        lines = _digital_lines(page)
        if scanned:
            if ocr is None:
                ocr = DocumentOcr()
                ocr.emit = emit
            lines = _reference_ocr(ocr, page, len(source), emit, continuation=True)
        margin = [] if scanned else [r for r in lines if _is_repeated_margin_line(source, number, r)]
        column_lines = [r for r in lines if r not in margin]
        split = _reference_column_split(column_lines, page, boundary, number)
        if split is not None:
            splits[str(number)] = split
        lines.sort(key=lambda r: (split is not None and r["box"][0] >= split, r["box"][1], r["box"][0]))
        if not scanned:
            lines = _join_numbered_publication_lines(lines, split)
        boxes = boundary["boxes"] if number == boundary["page"] else [[0, 0, page.rect.width, page.rect.height]]
        # A cited title mentioning an appendix does not qualify as a heading.
        # On a section's start page, ignore any heading above the section's own start
        # (protects against uncertain full-page boxes picking an earlier Methods heading).
        endings = [
            r for r in lines if _reference_section_end(r, lines, page, split, scanned)
            and any(b[0] <= r["box"][0] < b[2] and b[1] <= r["box"][1] < b[3] for b in boxes)
            and (
                number > boundary["page"]
                or r["box"][1] > boundary["y"] + 2
                or (split is not None and boundary.get("column") != "right" and r["box"][0] >= split)
            )
        ]
        end = endings[0] if endings else None
        prefix = lines[:lines.index(end)] if end else lines
        inside = [r for r in prefix if r['horizontal'] and not is_heading(r['text'])
                  and any(b[0] <= r['box'][0] < b[2] and b[1] <= r['box'][1] < b[3] for b in boxes)]
        numbered_body = _numbered_body_after_citations(inside if scanned else _citation_rows_without_folio(inside, page))
        if numbered_body is not None and not scanned:
            tail = inside[inside.index(numbered_body):]
            if split is not None and numbered_body['box'][0] < split:
                left = [r for r in tail if r['box'][0] < split]
                right = [r for r in tail if r['box'][0] >= split]
                if not any(_reference_number(r) is not None for r in left[1:]) and _citation_wraps(left, right, page.rect.height):
                    numbered_body = _numbered_body_after_citations(right)
                    tail = inside[inside.index(numbered_body):] if numbered_body is not None else []
            if (tail and not any(_reference_number(r) is not None for r in tail[1:])
                    and _citation_wraps_to_next_page(source, number, tail)):
                numbered_body = None
        if numbered_body is not None:
            end = numbered_body
            prefix = lines[:lines.index(end)]
            inside = [r for r in prefix if r['horizontal'] and not is_heading(r['text'])
                      and any(b[0] <= r['box'][0] < b[2] and b[1] <= r['box'][1] < b[3] for b in boxes)]
        if number > boundary["page"] and (not end or any(_reference_number(r) is not None for r in prefix)) and not _reference_continues(
                prefix, last_number, split, author_year=boundary.get("evidence") == "headed-author-year-citations",
                page=None if scanned else page, scanned=scanned):
            boundary["uncertain_end"] = dict(page=number, reason="unconfirmed-reference-continuation")
            emit({"type": "progress", "stage": "解析中", "value": None,
                  "message": f"第 {number + 1} 页未确认参考文献续页，不将后续正文自动纳入保护范围。"})
            break
        end_column = ("full" if split is None or (end and end["box"][0] < split < end["box"][2])
                      else "right" if end and end["box"][0] >= split else "left")
        if end and number not in boundary.get("uncertain_pages", []):
            inside_body = [r for r in inside if r not in margin]
            if number > boundary["page"] and not inside_body:
                boxes = []
            else:
                clipped = []
                cut = end['box'][1]
                if not scanned:
                    # Use the empty gap, not the first prose glyph's ink edge, to
                    # keep the following paragraph's taller font box outside.
                    above = [r['box'][3] for r in prefix if r.get('horizontal')
                             and (end_column == 'full' or (r['box'][0] >= split) == (end_column == 'right'))
                             and any(b[0] <= r['box'][0] < b[2] and b[1] <= r['box'][1] < b[3] for b in boxes)]
                    if above and max(above) < cut:
                        cut -= min(3, (cut-max(above)) / 2)
                for x0, y0, x1, y1 in boxes:
                    if end_column == "right":
                        if x0 < split:
                            clipped.append([x0, y0, min(x1, split), y1])
                        if x1 > split and cut > y0:
                            clipped.append([max(x0, split), y0, x1, cut])
                    elif end_column == "left":
                        if x0 < split and cut > y0:
                            clipped.append([x0, y0, min(x1, split), cut])
                    elif cut > y0:
                        clipped.append([x0, y0, x1, cut])
                boxes = clipped
        if boxes:
            areas[str(number)] = boxes
            if number > boundary["page"] and not end:
                whole.append(number)
            elif not scanned:
                furniture = _publisher_boxes(page, margin, column_lines)
                if furniture:
                    publisher[str(number)] = furniture
        if end:
            boundary["end"] = dict(page=number, y=end["box"][1], column=end_column,
                                   split_x=split, reason="numbered-body" if numbered_body is not None
                                   else "explicit-following-section")
            break
        numbers = [n for row in lines if any(b[0] <= row["box"][0] < b[2] and b[1] <= row["box"][1] < b[3]
                                             for b in boxes) and (n := _reference_number(row)) is not None]
        if numbers:
            last_number = numbers[-1]
    return areas, whole, splits, publisher, ocr


def pdf_boundary(source, control, emit):
    """Locate one or more bounded bibliography sections, rather than treating the tail as one."""
    boundary = _pdf_start(source, control, emit)
    if boundary and boundary.get('evidence') in {'cropped-terminal-numbered-columns',
                                                  'headed-terminal-numbered-columns'}:
        return boundary
    if not boundary:
        return None
    areas, whole, splits, publisher = {}, [], {}, {}
    uncertain = list(boundary.get("uncertain_pages", []))
    sections = []
    ocr = None
    current = boundary
    while current is not None:
        sec_areas, sec_whole, sec_splits, sec_publisher, ocr = _trace_reference_section(
            source, control, emit, current, ocr
        )
        for key, box_list in sec_areas.items():
            existing = areas.setdefault(key, [])
            for b in box_list:
                if b not in existing:
                    existing.append(b)
        for pno in sec_whole:
            if pno not in whole:
                whole.append(pno)
        splits.update(sec_splits)
        for key, pub_list in sec_publisher.items():
            existing = publisher.setdefault(key, [])
            for b in pub_list:
                if b not in existing:
                    existing.append(b)
        for pno in current.get("uncertain_pages", []):
            if pno not in uncertain:
                uncertain.append(pno)
        sections.append({
            "page": current["page"],
            "y": current["y"],
            "title": current.get("title", "References"),
            "column": current.get("column", "full"),
            "boxes": current.get("boxes", []),
            **({"end": current["end"]} if "end" in current else {}),
            **({"uncertain_end": current["uncertain_end"]} if "uncertain_end" in current else {}),
        })
        # Only scan for a subsequent independent References section (e.g. Nature/Science
        # Methods References) when the previous section terminated cleanly at a following heading.
        sec_end = current.get("end")
        if not sec_end or current.get("uncertain_end"):
            break
        nxt = _pdf_start_from(source, control, emit, start_page=sec_end["page"], after_end=sec_end, headed_only=True)
        if nxt is None or (nxt["page"] == current["page"] and abs(nxt["y"] - current["y"]) < 2):
            break
        current = nxt
    whole.sort()
    uncertain.sort()
    boundary["uncertain_pages"] = uncertain
    boundary["sections"] = sections
    if sections and "end" in sections[-1]:
        boundary["end"] = sections[-1]["end"]
    else:
        boundary.pop("end", None)
    if sections and "uncertain_end" in sections[-1]:
        boundary["uncertain_end"] = sections[-1]["uncertain_end"]
    else:
        boundary.pop("uncertain_end", None)
    boundary.update(page_boxes=areas, whole_pages=whole, column_splits=splits, publisher_boxes=publisher,
                    policy="bibliography-only-v4")
    from pymupdf import Rect
    pdf_boxes = {index: [list(Rect(b) * ~source[int(index)].transformation_matrix)
                         for b in reference_boxes(boundary, int(index))]
                 for index in areas if source[int(index)].cropbox.tl != (0, 0)}
    if pdf_boxes:
        boundary['pdf_boxes'] = pdf_boxes
    return boundary


def office_boundary(paragraphs, namespace, *, structured):
    """Find a heading in document order, excluding TOC and ordinary mentions."""
    for index, paragraph in enumerate(paragraphs):
        text = "".join(node.text or "" for node in paragraph.iter(f"{{{namespace}}}t")
                       if next(node.iterancestors(f"{{{namespace}}}p"), None) is paragraph).strip()
        if not is_heading(text):
            continue
        if structured:
            # Word headings have a heading style or outline level. TOC entries
            # have TOC styles and often a hyperlink/page number instead.
            style = paragraph.find(f"{{{namespace}}}pPr/{{{namespace}}}pStyle")
            outline = paragraph.find(f"{{{namespace}}}pPr/{{{namespace}}}outlineLvl")
            style_name = style.get(f"{{{namespace}}}val", "") if style is not None else ""
            if (any(link.get(f"{{{namespace}}}anchor", "").startswith("_Toc")
                    for link in paragraph.iter(f"{{{namespace}}}hyperlink"))
                    or any("Table of Contents" in str(node.attrib.values())
                           for ancestor in paragraph.iterancestors(f"{{{namespace}}}sdt")
                           for node in ancestor.iter(f"{{{namespace}}}docPartGallery"))):
                continue
            if not (re.match(r"^(?:Heading|标题)\d*", style_name, re.I) or outline is not None):
                continue
        following = paragraphs[index + 1:index + 30]
        following_text = ["".join(node.text or "" for node in candidate.iter(f"{{{namespace}}}t")
                                   if next(node.iterancestors(f"{{{namespace}}}p"), None) is candidate)
                          for candidate in following]
        numbered = numbered_evidence(following_text)
        automatic_numbering = False
        if structured:
            tagged = [p for p in following if p.find(f"{{{namespace}}}pPr/{{{namespace}}}numPr") is not None]
            automatic_numbering = len(tagged) >= 2
        dated_entries = sum(bool(re.search(r"\b(?:19|20)\d{2}\b", text)) for text in following_text)
        citation_entries = dated_entries >= 2 and sum(bool(text.strip()) for text in following_text) >= 2
        if numbered or automatic_numbering or (structured and citation_entries):
            return index
    return None
