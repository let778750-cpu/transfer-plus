"""Locate a printed bibliography in reading order before paragraph translation."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import re
import unicodedata

import pymupdf as fitz


_HEADING = re.compile(r"^(?:(?:\d+(?:\.\d+)*|[IVXLCDM]+)\s*[.)]?\s+)?"
                      r"(?:references?(?:\s+(?:cited|and\s+notes))?|notes\s+and\s+references|bibliograph(?:y|ies)|"
                      r"(?:works|literature)\s+cited|cited\s+(?:works|literature)|"
                      r"list\s+of\s+references|selected\s+references|参考文献|參考文獻|références|literaturverzeichnis)"
                      r"\s*[:.。]?$", re.I)
_END = re.compile(r"^(?:(?:[A-Z]|\d+(?:\.\d+)*)[.)]?\s+)?(?:"
                  r"appendi(?:x|ces)(?:\s+[\w.\-]+)?(?:\s*[:.\-–—]\s*.*|\s+.{1,75})?|"
                  r"(?:supplement(?:al|ary)?|supporting)\s+(?:information|materials?|methods?|data|figures?|results?)|"
                  r"acknowledg(?:e)?ments?|author(?:s?'?|ship)?\s+(?:contributions?|biograph(?:y|ies)|information)|"
                  r"(?:data|code)(?:\s+and\s+(?:data|code))?\s+availability|funding(?:\s+information)?|"
                  r"(?:competing|conflicts?\s+of|declaration\s+of\s+competing)\s+interests?|additional\s+information|"
                  r"publisher[’']?s\s+note|biograph(?:y|ies)|about\s+the\s+authors?|"
                  r"abstract|introduction|conclusions?|contents|notes|acknowledgements\s+and\s+disclosures|"
                  r"附录|附錄|致谢|致謝|补充材料)\s*[:.]?$", re.I)
_NUM = re.compile(r"^\s*(?:\[\s*(\d{1,4})\s*\]|(\d{1,4})\s*[.)])(?:\s+|(?=[A-Z\u3400-\u9fff])|$)")
_NAMED = re.compile(r"^\s*\[[^\]]{1,85}\b(?:18|19|20)\d\d[a-z]?\]", re.I)
_YEAR = re.compile(r"\b(?:18|19|20)\d{2}[a-z]?\b", re.I)
_VENUE = re.compile(r"(?:\bdoi(?:\s*:|\.org/)|\barxiv\b|\bproc(?:eedings)?[.\s]|\bjournal\b|"
                    r"\b(?:conference|press|transactions|publisher|workshop|symposium|springer|ieee|acm)\b|"
                    r"\b(?:vol\.|pp\.)\s*\d|\d+\s*[–-]\s*\d+)", re.I)
_AUTHOR = re.compile(r"\b(?:[A-ZÀ-ÖØ-Þ]\.|et\s+al\.)|^[A-ZÀ-ÖØ-Þ][\w’'-]+,\s+[A-ZÀ-ÖØ-Þ]", re.UNICODE)
_FULL_NAMES = re.compile(r"\b[A-ZÀ-ÖØ-Þ][a-zà-ÿ’'-]+(?: [A-ZÀ-ÖØ-Þ][a-zà-ÿ’'-]+){1,3}"
                         r",? (?:and |& )?[A-ZÀ-ÖØ-Þ][a-zà-ÿ’'-]+ [A-ZÀ-ÖØ-Þ][a-zà-ÿ’'-]+")
_MARGIN_NUMBER = re.compile(r"(?:page\s+)?\d+(?:\s*(?:of|/)\s*\d+)?", re.I)


@dataclass
class _Line:
    page: int
    box: fitz.Rect
    text: str
    size: float
    bold: bool
    lane: int = 0


def _plain(text):
    plain = " ".join(unicodedata.normalize("NFKC", text).split())
    return re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", plain)


def _printed_lines(page):
    lines = []
    for block in page.get_text("dict", flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)["blocks"]:
        for line in block.get("lines", ()):
            if line["dir"][0] < .96:
                continue
            spans = [s for s in line["spans"] if s.get("alpha", 255) and s.get("char_flags", 24) & 24]
            if not spans:
                continue
            text = _plain("".join(s["text"] for s in spans))
            if not text:
                continue
            main = max(spans, key=lambda s: len(s["text"].strip()))
            lines.append(_Line(page.number, fitz.Rect(line["bbox"]), text, main["size"],
                               bool(main["flags"] & 16) or bool(re.search(r"bold|medi|cmbx|sfbx", main["font"], re.I))))
    return lines


def _gutter(lines, width):
    long = [l.box for l in lines if l.box.width > width * .18]
    choices = []
    for pct in range(35, 67):
        x = width*pct/100
        left = sum(b.x1 <= x+1 for b in long)
        right = sum(b.x0 >= x-1 for b in long)
        cross = len(long) - left - right
        if min(left, right) >= 3 and cross <= max(2, min(left, right) * .33):
            choices.append((cross, abs(pct-50), x))
    return min(choices)[-1] if choices else None


def _join_rows(items, lane):
    rows = []
    for line in sorted(items, key=lambda l: ((l.box.y0 + l.box.y1)/2, l.box.x0)):
        line.lane = lane
        mid = (line.box.y1 + line.box.y0)/2
        if rows:
            row = rows[-1]
            # PDF exporters sometimes put each surname, number or italic phrase
            # on a separate object on the same printed baseline.
            if abs(mid-(row.box.y0+row.box.y1)/2) <= min(row.size, line.size)*.32:
                if line.box.x0 < row.box.x0:
                    row.text = line.text + " " + row.text
                else:
                    row.text += " " + line.text
                row.box |= line.box
                row.size = max(row.size, line.size)
                continue
        rows.append(line)
    return rows


def _margin_key(line, height):
    y = (line.box.y0 + line.box.y1) / (2*height)
    if y > .16 and y < .86:
        return None
    normalized = re.sub(r"\b\d+\b", "#", line.text.casefold())
    return normalized, round(y*100)


def _ordered(page_lines, width):
    split = _gutter(page_lines, width)
    if split is None:
        return _join_rows(page_lines, 0)
    across, rest = [], []
    for l in page_lines:
        (across if l.box.x0 < split-width*.07 and l.box.x1 > split+width*.07 else rest).append(l)
    bands = []
    for line in sorted(across, key=lambda l:l.box.y0):
        before = [r for r in rest if r.box.y0 < line.box.y0-2]
        rest = [r for r in rest if r.box.y0 >= line.box.y0-2]
        bands.append((before, line))
    bands.append((rest, None))
    ordered = []
    for group, boundary in bands:
        ordered.extend(_join_rows([l for l in group if (l.box.x0+l.box.x1)/2 < split], 0))
        ordered.extend(_join_rows([l for l in group if (l.box.x0+l.box.x1)/2 >= split], 1))
        if boundary is not None:
            boundary.lane = -1
            ordered.append(boundary)
    return ordered


def _number(text):
    match = _NUM.match(text)
    return int(match[1] or match[2]) if match else None


def _evidence(rows):
    if not rows:
        return False
    lines = [r.text for r in rows]
    text = " ".join(lines)
    if not (_YEAR.search(text) or _VENUE.search(text)):
        return False
    numbers = [n for s in lines if (n := _number(s)) is not None]
    if len(set(numbers)) >= 2 and (_AUTHOR.search(text) or _VENUE.search(text)):
        return True
    if any(_NAMED.match(s) for s in lines):
        return True
    return bool((_AUTHOR.search(text) or _FULL_NAMES.search(text)) and (_YEAR.search(text) or _VENUE.search(text)) and
                (numbers or len(_YEAR.findall(text)) >= 2 or _VENUE.search(text)))


def _anonymous_start(rows, i, page_count):
    row = rows[i]
    if (page_count > 2 and row.page < page_count * .38) or _number(row.text) is None:
        return False
    # Numbered experimental instructions/results are not a bibliography. Three
    # consecutive independent entries must each look like a complete citation.
    matches = []
    for j, sample in enumerate(rows[i:i+33]):
        if _END.fullmatch(sample.text):
            break
        n = _number(sample.text)
        if n is not None:
            matches.append((j, n))
            if len(matches) == 4:
                break
    if len(matches) < 3 or any(b[1] != a[1]+1 for a,b in zip(matches, matches[1:])):
        return False
    for k, (j, _) in enumerate(matches[:3]):
        end = matches[k+1][0] if k+1<len(matches) else min(j+6, len(rows)-i)
        text = " ".join(s.text for s in rows[i+j:i+end])
        if not ((_YEAR.search(text) or _VENUE.search(text)) and _AUTHOR.search(text)):
            return False
    return True


def _end_heading(line, heading_size):
    text = line.text.rstrip(" .:")
    if (_END.fullmatch(text) or re.match(r"^(?:作者简介|作者介绍|作者簡介|通讯作者|附录|附錄|"
            r"[（(]?(?:责任编辑|编辑)[：:]|(?:disclaimer/)?publisher[’']s note[:.]|"
            r"(?:figure|fig\.|table)\s+[A-Z]?\d+[a-z]?\s*[:.]\s|"
            r"this figure\s+[\"“]|(?:author biographies|correspondence)\s*[:.]|"
            r"(?:appendix|appendices|supporting (?:information|material))\s+(?:for|to|[A-Z][.:])\b)", text, re.I)
            or re.match(r"^.{2,61}\((?:student |senior |life |fellow,? |affiliate )?(?:member,?\s+)?IEEE\)"
                        r"\s*(?:is|was|received|earned|has|asso-)", text, re.I)):
        return True
    # Unlabelled appendices often start "A Experimental setup", not "Appendix".
    return bool((line.bold or line.size >= heading_size*1.06)
                and re.fullmatch(r"[A-Z](?:\.\d+)*[.)]?\s+[A-Z][\w –,:-]{2,80}", text))


def _citation_in_mixed_list(items):
    # Science-style "References and Notes" intersperses numbered prose notes
    # with genuine citations. A year alone does not make a note a reference.
    text = " ".join(line.text for line in items)
    return bool((_AUTHOR.search(text) or _FULL_NAMES.search(text) or _NAMED.match(text))
                and (_YEAR.search(text) or _VENUE.search(text)) or
                re.search(r"https?://(?:dx\.)?doi\.org/10\.\d{4,9}/", text, re.I))


def bibliography_regions(doc):
    """Return confirmed source regions in unrotated, top-left PDF points."""
    raw = [_printed_lines(p) for p in doc]
    margin_counts = Counter()
    for p, lines in zip(doc, raw):
        margin_counts.update({k for l in lines if (k := _margin_key(l, p.rect.height)) is not None})
    rows = []
    for p, lines in zip(doc, raw):
        visible = [l for l in lines if not ((k := _margin_key(l, p.rect.height)) is not None
                   and (_MARGIN_NUMBER.fullmatch(l.text) or
                        (margin_counts[k] >= 2 and not _HEADING.fullmatch(l.text)
                         and not _NUM.match(l.text) and not _NAMED.match(l.text))))]
        rows.extend(_ordered(visible, p.rect.width))

    chosen = []
    active = False
    heading_size = 0
    mixed = False
    notes_item = []
    for i, line in enumerate(rows):
        if active and i and line.page != rows[i-1].page:
            # A bibliography often ends at a page break. A subsequent page
            # full of plots or other prose needs fresh citation evidence.
            first = []
            for other in rows[i:i+28]:
                if other.page != line.page or _end_heading(other, heading_size):
                    break
                first.append(other)
            if not _evidence(first):
                tail = " ".join(r.text for r in first[:4])
                continuation = bool(first and (not re.search(r"[.?!]$", rows[i-1].text)
                                    and (_VENUE.search(tail) or _YEAR.search(tail))
                                    or any(_number(r.text) is not None for r in first[:4])))
                active = continuation
        if _HEADING.fullmatch(line.text):
            if notes_item:
                if _citation_in_mixed_list(notes_item):
                    chosen.extend(notes_item)
                notes_item.clear()
            mixed = "notes" in line.text.casefold()
            if active:
                chosen.append(line)
                continue
            window = []
            for later in rows[i+1:i+29]:
                if _end_heading(later, line.size) or _HEADING.fullmatch(later.text):
                    break
                window.append(later)
            active = _evidence(window)
            if active:
                heading_size = line.size
        elif active and _end_heading(line, heading_size):
            active = False
        elif not active and _anonymous_start(rows, i, len(doc)):
            active = True
            heading_size = line.size * 1.15
        if notes_item and (not active or _number(line.text) is not None or _NAMED.match(line.text)):
            if _citation_in_mixed_list(notes_item):
                chosen.extend(notes_item)
            notes_item.clear()
        if active:
            if mixed and not _HEADING.fullmatch(line.text):
                notes_item.append(line)
            else:
                chosen.append(line)
        else:
            mixed = False
    if notes_item and _citation_in_mixed_list(notes_item):
        chosen.extend(notes_item)
    result = {}
    prev = None
    for line in chosen:
        rect = line.box + (-.65, -.65, .65, .65)
        page_boxes = result.setdefault(line.page, [])
        if (prev is not None and (prev.page,prev.lane)==(line.page,line.lane)
                and -.5 * line.size <= rect.y0 - page_boxes[-1].y1 <= .7 * line.size
                and min(rect.x1,page_boxes[-1].x1) > max(rect.x0,page_boxes[-1].x0)):
            page_boxes[-1] |= rect
        else:
            page_boxes.append(rect)
        prev = line
    return result


def protect_bibliography(model, by_page):
    """Classify once per native layout pass, before batching or any model calls."""
    import numpy as np
    from babeldoc.docvision.base_doclayout import YoloBox
    original = model.handle_document

    def with_bibliography(pages, doc, config, debug):
        source = bibliography_regions(doc)
        by_page.update({i:[tuple(r) for r in boxes] for i, boxes in source.items()})
        for projection, layout in original(pages, doc, config, debug):
            boxes = source.get(projection.page_number, ())
            if boxes:
                layout.names = dict(layout.names) if isinstance(layout.names,dict) else dict(enumerate(layout.names))
                cls = max(layout.names,default=-1)+1
                layout.names[cls] = "protected_bibliography"
                layout.boxes.extend(YoloBox(xyxy=np.asarray(tuple(r),dtype=np.float32),
                                           conf=np.float32(1),cls=np.int64(cls)) for r in boxes)
            yield projection, layout
    model.handle_document = with_bibliography
    return model
