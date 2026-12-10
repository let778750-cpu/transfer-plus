"""Verify bibliography text at its printed position and retain its source URI links."""
from collections import Counter, defaultdict
import math
import re
import unicodedata
from urllib.parse import urlsplit

import pymupdf as fitz

from .figure_artwork import figure_boxes_on_page


_FOLIO = re.compile(r"(?:page\s*)?(?:\d+|[ivxlcdm]{1,8})(?:\s*(?:of|/)\s*\d+)?", re.I)
_LIGATURES = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi",
                            "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st", "\u00ad": "-"})
_FLAGS = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES


def _compact(text):
    return "".join(unicodedata.normalize("NFC", text.translate(_LIGATURES)).split())


def _margin_key(text, rect, height):
    center = (rect.y0 + rect.y1) / (2 * height)
    if .16 < center < .86 or len(text) > 190:
        return None
    return round(center * 100), re.sub(r"\b\d+\b", "#", " ".join(text.casefold().split()))


def running_margins(source_doc, by_page, check=lambda: None):
    """Only repeated, position-matched edge text is eligible as a running head."""
    if not any(by_page.values()):
        return set()
    counts = Counter()
    for page in source_doc:
        check()
        bounds = page.rect * page.derotation_matrix
        keys = set()
        for band in (fitz.Rect(0, 0, bounds.width, .18 * bounds.height),
                     fitz.Rect(0, .84 * bounds.height, bounds.width, bounds.height)):
            for block in page.get_text("dict", clip=band, flags=_FLAGS)["blocks"]:
                for line in block.get("lines", ()):
                    text = "".join(s["text"] for s in line["spans"])
                    key = _margin_key(text, fitz.Rect(line["bbox"]), bounds.height)
                    if key is not None:
                        keys.add(key)
        counts.update(keys)
    return {k for k, count in counts.items() if count >= 2}


def _page_regions(page, boxes):
    return [r for r in figure_boxes_on_page(page, boxes) if not r.is_empty]


def _compatible(source, output):
    return (source.mediabox == output.mediabox and source.cropbox == output.cropbox
            and source.rotation == output.rotation)


def _text_rows(page, regions, margins):
    """Group actual ink origins by region, baseline and line direction in page space."""
    lanes = [defaultdict(list) for _ in regions]
    buckets = defaultdict(list)
    for i, r in enumerate(regions):
        for band in range(math.floor(r.y0 / 24), math.floor(r.y1 / 24) + 1):
            buckets[band].append((i, r))
    height = (page.rect * page.derotation_matrix).height
    outside_text = False
    flags = fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES
    for block in page.get_text("rawdict", flags=flags)["blocks"]:
        for line in block.get("lines", ()):
            dx, dy = line["dir"]
            angle = round(math.atan2(dy, dx), 2)
            outside = []
            for span in line["spans"]:
                if not span.get("alpha", 255) or not span.get("char_flags", 24) & 24:
                    continue
                previous = None
                for glyph in span["chars"]:
                    ch = glyph["c"]
                    if ch.isspace() or not ch:
                        previous = None
                        continue
                    b = glyph["bbox"]
                    x, y = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
                    region = next((i for i,r in buckets[math.floor(y / 24)]
                                   if r.x0 <= x <= r.x1 and r.y0 <= y <= r.y1), None)
                    if region is None:
                        outside.append(ch)
                        previous = None
                        continue
                    x, y = glyph["origin"]
                    lane = lanes[region][angle]
                    # MuPDF expands a single ffi/ff ligature into an ink glyph
                    # followed by zero-advance characters at its trailing edge.
                    # Keep those with their printed glyph before spatial sorting;
                    # the next glyph can start at the exact same coordinate.
                    zero = abs(dx) > .99 and b[2] - b[0] < .015 or abs(dy) > .99 and b[3] - b[1] < .015
                    if zero and previous is not None and previous[0] == region and abs(previous[1] - y) < .1:
                        v, u, letters = lane[-1]
                        lane[-1] = (v, u, letters + ch)
                    else:
                        lane.append((round(-x * dy + y * dx, 2), x * dx + y * dy, ch))
                    previous = (region, y)
            if outside and margins is not None and not outside_text:
                text = "".join(c["c"] for s in line["spans"] for c in s["chars"])
                key = _margin_key(text, fitz.Rect(line["bbox"]), height)
                if key is None or key not in margins and not _FOLIO.fullmatch(text.strip()):
                    outside_text = True
    groups = []
    for directions in lanes:
        rows = []
        for angle, chars in sorted(directions.items()):
            baseline = None
            row = []
            for across, along, ch in sorted(chars, key=lambda c:c[0]):
                if baseline is None or across > baseline + .45:
                    if row:
                        ordered = sorted(row, key=lambda v: v[0])
                        rows.append((angle, baseline, ordered[0][0], _compact("".join(p[1] for p in ordered))))
                    baseline, row = across, []
                row.append((along, ch))
            if row:
                ordered = sorted(row, key=lambda v: v[0])
                rows.append((angle, baseline, ordered[0][0], _compact("".join(p[1] for p in ordered))))
        groups.append(rows)
    return groups, outside_text


def _same_ink_positions(source, target, rect):
    """For co-located accents or split ligature spans, compare every glyph once."""
    def glyphs(page):
        raw = page.get_text("rawdict", clip=rect + (-4, -4, 4, 4),
                            flags=fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES)
        for block in raw["blocks"]:
            for line in block.get("lines", ()):
                direction = tuple(round(n, 2) for n in line["dir"])
                for span in line["spans"]:
                    if not span.get("alpha", 255) or not span.get("char_flags", 24) & 24:
                        continue
                    for ch in span["chars"]:
                        b = ch["bbox"]
                        if ch["c"].isspace() or not rect.contains(fitz.Point((b[0]+b[2])/2, (b[1]+b[3])/2)):
                            continue
                        yield (ch["c"], direction), ch["origin"]

    grid = defaultdict(list)
    for identity, (x, y) in glyphs(source):
        grid[identity, math.floor(x), math.floor(y)].append((x, y))
    for identity, (x, y) in glyphs(target):
        matches = []
        # PDF font subsetting can accumulate a fraction of a point of advance
        # across one long line. Match occurrences bijectively within that bound.
        for bx in range(math.floor(x-.45), math.floor(x+.45)+1):
            for by in range(math.floor(y-.45), math.floor(y+.45)+1):
                key = identity, bx, by
                for i, (u, v) in enumerate(grid.get(key, ())):
                    if abs(u-x) <= .45 and abs(v-y) <= .45:
                        matches.append(((u-x)**2 + (v-y)**2, key, i))
        if not matches:
            return False
        _, key, i = min(matches)
        grid[key].pop(i)
    return not any(grid.values())

def _http_link(link):
    uri = link.get("uri", "")
    if not isinstance(uri, str) or any(ord(c) < 32 for c in uri):
        return False
    try:
        parts = urlsplit(uri)
        return (link["kind"] == fitz.LINK_URI and parts.scheme.lower() in {"http","https"}
                and bool(parts.hostname) and parts.username is None and parts.password is None)
    except ValueError:
        return False


def _links(page, regions):
    for link in page.get_links():
        if not _http_link(link):
            continue
        # Link rectangles reported by get_links are displayed coordinates;
        # insert_link and text extraction expect unrotated page coordinates.
        box = fitz.Rect(link["from"]) * page.derotation_matrix
        if not box.is_empty and any((r + (-2, -2, 2, 2)).contains(box) for r in regions):
            yield link["uri"], box


def _same_anchor(a, b):
    return max(abs(x-y) for x, y in zip(a, b)) <= .75


def _unique_links(page, regions):
    seen = []
    for uri, box in _links(page, regions):
        if not any(uri == previous and _same_anchor(box, rect) for previous, rect in seen):
            seen.append((uri, box))
    return seen


def restore_reference_links(original, output, by_page, check=lambda:None):
    """Recreate missing in-region links only at matching original printed text."""
    added = 0
    for i, boxes in by_page.items():
        check()
        if not boxes:
            continue
        source, dest = original[i], output[i]
        if not _compatible(source, dest):
            continue
        existing = [(link.get("uri"), fitz.Rect(link["from"]) * dest.derotation_matrix)
                    for link in dest.get_links()]
        expected = _unique_links(source, _page_regions(source, boxes))
        for uri, rect in expected:
            if any(uri != other_uri and _same_anchor(rect, other) for other_uri, other in expected):
                continue
            if any(_same_anchor(rect, other) or
                   (rect & other).get_area() > .25 * min(rect.get_area(), other.get_area())
                   for _, other in existing):
                continue
            # Start at the original clickable rectangle. Padding can pull an
            # adjacent word into one crop after tiny font advance differences.
            for padding in (0, .5, 1):
                clip = rect + (-padding, -padding, padding, padding)
                text = _compact(source.get_textbox(clip))
                if text:
                    if text == _compact(dest.get_textbox(clip)):
                        dest.insert_link({"kind": fitz.LINK_URI, "from": rect, "uri": uri})
                        existing.append((uri, rect))
                        added += 1
                    break
    return added


def audit_reference_page(source, output, boxes, margins=()):
    """Return (bibliography-only page, located findings) after reopening the PDF."""
    if not boxes:
        return False, []
    regions = _page_regions(source, boxes)
    if not regions:
        return False, []
    number = source.number + 1
    if not _compatible(source, output):
        return False, [{"type": "bibliography_review", "reason":"reference_geometry_changed","page":number}]
    printed, outside = _text_rows(source, regions, margins)
    result, _ = _text_rows(output, regions, None)
    issues = []
    for rect, src, dst in zip(regions, printed, result):
        if (len(src) != len(dst) or any(a[3] != b[3] or abs(a[0]-b[0]) > .02
                or abs(a[1]-b[1]) > 1.5 or abs(a[2]-b[2]) > 2 for a,b in zip(src,dst))):
            if _same_ink_positions(source, output, rect):
                continue
            issues.append({"type":"bibliography_review","reason":"reference_text_changed","page":number,
                           "region":list(rect),"excerpt":" ".join(source.get_textbox(rect).split())[:100]})
    expected = _unique_links(source, regions)
    active = _unique_links(output, regions)
    for uri, rect in expected:
        same_place = [target for target, other in active if _same_anchor(rect, other)]
        if same_place != [uri] or any(other != uri and _same_anchor(rect, b) for other, b in expected):
            issues.append({"type":"bibliography_review","reason":"reference_link_changed","page":number,
                           "region":list(rect),"excerpt":uri[:120]})
    for target, rect in active:
        if not any(_same_anchor(rect, other) for _, other in expected):
            issues.append({"type":"bibliography_review","reason":"reference_link_changed","page":number,
                           "region":list(rect),"excerpt":target[:120]})
    return any(printed) and not outside, issues
