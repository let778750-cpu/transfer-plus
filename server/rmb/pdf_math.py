"""Prepare legacy math fonts and keep geometrically confirmed inline radicals together.

The native reader can decode a visible Type 1 math glyph as a Latin letter.
Change only the engine copy and keep original font programs and drawing paths.
"""

from collections import Counter, defaultdict
import json
from pathlib import Path
import re


def _cmap(mapping):
    pairs = [f"<{code:02X}> <{text.encode('utf-16-be').hex()}>" for code, text in sorted(mapping.items())]
    groups = []
    for start in range(0, len(pairs), 100):
        group = pairs[start : start + 100]
        groups.extend([f"{len(group)} beginbfchar", *group, "endbfchar"])
    return "\n".join(
        [
            "/CIDInit /ProcSet findresource begin",
            "12 dict begin begincmap",
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
            "/CMapName /TransferMath def /CMapType 2 def",
            "1 begincodespacerange <00> <FF> endcodespacerange",
            *groups,
            "endcmap CMapName currentdict /CMap defineresource pop end end",
        ]
    ).encode("ascii")


def _set_map(doc, font, mapping):
    ref = doc.get_new_xref()
    doc.update_object(ref, "<<>>")
    doc.update_stream(ref, _cmap(mapping))
    doc.xref_set_key(font, "ToUnicode", f"{ref} 0 R")


def _standard_symbol(doc, ref):
    return (
        doc.xref_get_key(ref, "Subtype") == ("name", "/Type1")
        and doc.xref_get_key(ref, "BaseFont") == ("name", "/Symbol")
        and all(
            doc.xref_get_key(ref, k)[0] == "null"
            for k in ("Encoding", "ToUnicode", "Widths", "FontDescriptor")
        )
    )


def _clone_dictionary(doc, owner, key):
    kind, value = doc.xref_get_key(owner, key)
    if kind == "xref":
        value = doc.xref_object(int(value.split()[0]), compressed=True)
    elif kind != "dict":
        return None
    ref = doc.get_new_xref()
    doc.update_object(ref, value)
    return ref


def _font_resources(doc, page):
    owner = page.xref
    visited = set()
    while owner and doc.xref_get_key(owner, "Resources")[0] == "null":
        if owner in visited:
            return None
        visited.add(owner)
        kind, parent = doc.xref_get_key(owner, "Parent")
        owner = int(parent.split()[0]) if kind == "xref" else None
    if not owner:
        return None
    resources = _clone_dictionary(doc, owner, "Resources")
    if not resources:
        return None
    fonts = _clone_dictionary(doc, resources, "Font")
    if not fonts:
        return None
    doc.xref_set_key(resources, "Font", f"{fonts} 0 R")
    doc.xref_set_key(page.xref, "Resources", f"{resources} 0 R")
    return fonts


def _short_rules(page):
    bars = []
    for drawing in page.get_drawings():
        r = drawing["rect"]
        if (
            5 < r.width < 120
            and r.height <= 1.2
            and len(drawing["items"]) == 1
            and drawing["items"][0][0] in ("l", "re")
        ):
            bars.append(r)
    return bars


def _numeric_tail(chars, x0, x1, em):
    """Include the coefficient and the RHS only when they share a text baseline."""
    operators = [
        (xy, bb) for z, _, xy, bb in chars if chr(z) == "=" and x1 - 0.1 * em <= bb[0] <= x1 + 0.8 * em
    ]
    if len(operators) != 1:
        return x0, x1
    (opx, baseline), _ = operators[0]
    row = sorted((bb[0], bb[2], chr(z)) for z, _, xy, bb in chars if abs(xy[1] - baseline) < 0.16 * em)
    after = []
    end = opx
    for x, right, c in row:
        if x < opx - 0.02:
            continue
        if after and x - end > 0.6 * em:
            break
        after.append((x, right, c))
        end = right
    m = re.match(r"=[+−-]?[0-9]+(?:\.[0-9]+)?", "".join(c for _, _, c in after))
    if not m:
        return x0, x1
    right = after[m.end() - 1][1]
    left = []
    start = x0
    for x, end, c in reversed(row):
        if end > x0 + 0.1 * em:
            continue
        if start - end > 0.45 * em or not re.fullmatch(r"[0-9.]", c):
            break
        left.append((x, end, c))
        start = x
    if left and re.fullmatch(r"\d+(?:\.\d+)?", "".join(c for _, _, c in reversed(left))):
        x0 = left[-1][0]
    return x0, max(right, x1)


def _fractional_radicals(page):
    import pymupdf

    spans = page.get_texttrace()
    chars = [c for span in spans for c in span["chars"]]
    anchors = [(s["font"], s["size"], c) for s in spans for c in s["chars"] if c[0] == 0xFFFD and c[1] > 0]
    if not anchors:
        return [], {}
    bars = _short_rules(page)
    groups = []
    for font, size, (uc, gid, (x, y), bbox) in anchors:
        candidates = [
            bar for bar in bars if abs(bar.x0 - bbox[2]) < 0.2 * size and abs(bar.y1 - y) < 0.2 * size
        ]
        if len(candidates) != 1:
            continue
        top = candidates[0]
        fractions = [
            b
            for b in bars
            if x < b.x0 < top.x0 + 0.45 * size
            and abs(b.x1 - top.x1) < 0.5 * size
            and 0.4 * size < b.y0 - top.y0 < 1.5 * size
        ]
        if len(fractions) != 1:
            continue
        frac = fractions[0]
        digits = [
            xy[1]
            for z, _, xy, bb in chars
            if chr(z).isascii() and chr(z).isdigit() and frac.x0 - 1 <= (bb[0] + bb[2]) / 2 <= frac.x1 + 1
        ]
        if not any(top.y1 < v <= frac.y0 for v in digits) or not any(
            frac.y1 < v <= frac.y1 + size for v in digits
        ):
            continue
        near = [
            c
            for c in chars
            if top.y0 < c[2][1] < frac.y1 + size
            and x - 5 * size < c[2][0] < top.x1 + 8 * size
            and not chr(c[0]).isspace()
        ]
        first, last = _numeric_tail(near, x, top.x1, size)
        rect = pymupdf.Rect(first - 0.1, top.y0 - 0.12 * size, last + 0.1, frac.y1 + 0.9 * size)
        groups.append((font, gid, (x, y), rect))
    # Only remap a page-local byte when every occurrence belongs to a confirmed formula.
    total = Counter((font, glyph[1]) for font, _, glyph in anchors)
    return groups, total


def _confirmed_font_codes(page, groups, total, il, doc):
    fonts = {f[4]: f for f in page.get_fonts(full=True) if f[6] == 0 and f[2] == "Type1"}
    found = Counter((font, gid) for font, gid, _, _ in groups)
    # Match the displayed glyph with the font resource and encoded byte in native IR.
    matched = defaultdict(list)
    for font, gid, (x, y), rect in groups:
        if total[font, gid] != found[font, gid]:
            continue
        hits = [
            v
            for v in il["pdf_character"]
            if v.get("xobj_id") == 0
            and abs(v["box"]["x"] - x) < 0.05
            and abs(page.rect.height - v["box"]["y"] - y) < 0.05
            and v["pdf_style"]["font_id"] in fonts
            and 0 < v.get("pdf_character_id", -1) <= 255
        ]
        if len(hits) != 1:
            continue
        ch = hits[0]
        name = ch["pdf_style"]["font_id"]
        ref = fonts[name][0]
        if (
            not re.fullmatch(r"[A-Za-z0-9._-]+", name)
            or fonts[name][3].split("+")[-1] != font
            or doc.xref_get_key(ref, "ToUnicode")[0] != "null"
        ):
            continue
        code = ch["pdf_character_id"]
        matched[name, ref].append((code, tuple(rect)))

    maps = {}
    boxes = []
    for (name, ref), matches in matched.items():
        uses = Counter(
            v.get("pdf_character_id")
            for v in il["pdf_character"]
            if v.get("xobj_id") == 0 and v["pdf_style"]["font_id"] == name
        )
        # A partial ToUnicode map can change how a reader falls back for
        # other bytes. Only clone a font used exclusively by approved objects.
        confirmed = Counter(code for code, _ in matches)
        if confirmed == uses:
            maps[name, ref] = {code: chr(0xE000 + code) for code in confirmed}
            boxes.extend(rect for _, rect in matches)
    return maps, boxes


def prepare_math(source, destination):
    """Return engine input and per-page inline formula boxes. Never modify source."""
    import pymupdf

    source = Path(source)
    destination = Path(destination)
    if source.resolve() == destination.resolve():
        raise ValueError("Expected a separate engine input")
    with pymupdf.open(source) as doc:
        pending = {}
        symbol = set()
        for i, page in enumerate(doc):
            fonts = page.get_fonts(full=True)
            symbol.update(
                f[0] for f in fonts if f[1:4] == ("n/a", "Type1", "Symbol") and _standard_symbol(doc, f[0])
            )
            if page.rotation or page.rect != page.mediabox or page.rect != page.cropbox:
                continue
            if not any(
                f[1] != "n/a"
                and f[2] == "Type1"
                and f[6] == 0
                and doc.xref_get_key(f[0], "ToUnicode")[0] == "null"
                for f in fonts
            ):
                continue
            groups, total = _fractional_radicals(page)
            if groups:
                pending[i] = (groups, total)
        boxes = {}
        if pending:
            from babeldoc import _rust_il
            from babeldoc.rust_debug_service import RustDebugSerializerService

            native = _rust_il.parse_prepared_pdf(str(source), json.dumps({"pages": list(pending)}))
            artifact = (
                RustDebugSerializerService().materialize_document(native.artifact())
                if native is not None
                else {}
            )
            for il in artifact.get("page", []):
                i = il["page_number"]
                if i not in pending:
                    continue
                page = doc[i]
                groups, total = pending[i]
                maps, approved = _confirmed_font_codes(page, groups, total, il, doc)
                if not maps:
                    continue
                fonts = _font_resources(doc, page)
                if fonts is None:
                    continue
                for (name, ref), mapping in maps.items():
                    if doc.xref_get_key(fonts, name) != ("xref", f"{ref} 0 R"):
                        raise ValueError("Font resource changed unexpectedly")
                    clone = doc.get_new_xref()
                    doc.update_object(clone, doc.xref_object(ref, compressed=True))
                    _set_map(doc, clone, mapping)
                    doc.xref_set_key(fonts, name, f"{clone} 0 R")
                boxes[i] = approved
        if symbol:
            cmap = doc.get_new_xref()
            doc.update_object(cmap, "<< >>")
            doc.update_stream(cmap, Path(__file__).with_name("symbol-unicode.cmap").read_bytes())
            for ref in symbol:
                doc.xref_set_key(ref, "ToUnicode", f"{cmap} 0 R")
        if not boxes and not symbol:
            return source, {}
        doc.save(destination)
        return destination, boxes


def add_math_boxes(model, regions):
    if not regions:
        return model
    import numpy as np
    from babeldoc.docvision.base_doclayout import YoloBox

    handle = model.handle_document

    def with_regions(pages, doc, config, debug):
        for proj, layout in handle(pages, doc, config, debug):
            boxes = regions.get(proj.page_number)
            if boxes:
                layout.names = dict(layout.names)
                cls = max(layout.names) + 1
                layout.names[cls] = "formula"
                for box in boxes:
                    layout.boxes.append(
                        YoloBox(xyxy=np.asarray(box, dtype=np.float32), conf=np.float32(1), cls=np.int64(cls))
                    )
            yield proj, layout

    model.handle_document = with_regions
    return model
