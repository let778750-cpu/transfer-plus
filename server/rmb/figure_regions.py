"""Separate figure artwork from captions before the native paragraph pass.

Coordinates are unrotated, top-left PDF points, as returned by the pinned ONNX
layout model and PyMuPDF text extractor. No OCR or translation call is made.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

import pymupdf as fitz


# A caption prefix has punctuation after the identifier. A prose reference
# such as "Figure 2 shows ..." is deliberately insufficient geometric evidence.
_CAPTION = re.compile(
    r"^\s*(figure|fig\.?|table|tab\.?)\s*([A-Z]?\d+(?:[.\-]\d+)*[a-z]?)"
    r"\s*[.:|\u2013\u2014]\s*(?=\S)|^\s*(图|表)\s*\d+\s*[.:：|]\s*(?=\S)", re.I
)
_PANEL = re.compile(r"^\s*\(([A-Za-z])\)\s+\S.{2,}")
_FIGURE = {"figure", "image", "chart"}
_CAPTION_LAYOUTS = {"figure_caption", "caption", "caption_hybrid", "table_caption",
                    "figure_title", "table_title", "table_footnote", "formula_caption"}
_TABLE = {"table", "table_body"}


@dataclass
class _Line:
    text: str
    box: fitz.Rect
    block: int
    row: int


def _source_lines(page):
    lines = []
    flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
    for block_no, block in enumerate(page.get_text("dict", flags=flags)["blocks"]):
        for row, line in enumerate(block.get("lines", ())):
            if abs(line["dir"][1]) > 0.05 or line["dir"][0] < 0:
                continue
            spans = line["spans"]
            if not any(s.get("alpha", 255) and s.get("char_flags", 24) & 24 for s in spans):
                continue
            lines.append(_Line("".join(s["text"] for s in spans).strip(),
                               fitz.Rect(line["bbox"]), block_no, row))
    return lines


def _overlap(a, b):
    return (a & b).get_area() / max(0.001, a.get_area())


def _beside(figure, caption):
    width = min(figure.x1, caption.x1) - max(figure.x0, caption.x0)
    if width < 0.4 * min(figure.width, caption.width):
        return float("inf")
    distance = min(abs(figure.y0 - caption.y1), abs(figure.y1 - caption.y0))
    return distance if distance <= max(28, 4 * caption.height) else float("inf")


def _remainder(rect, protected):
    """Remove the caption/table intersection without enlarging either region."""
    inside = rect & protected
    if inside.is_empty:
        return [rect]
    pieces = ((rect.x0, rect.y0, rect.x1, inside.y0),
              (rect.x0, inside.y1, rect.x1, rect.y1),
              (rect.x0, inside.y0, inside.x0, inside.y1),
              (inside.x1, inside.y0, rect.x1, inside.y1))
    return [fitz.Rect(p) for p in pieces if p[2] > p[0] and p[3] > p[1]]


def _caption_lines(first, lines):
    """Follow only contiguous typeset lines of the same block and text column."""
    selected = [first]
    for item in lines:
        if item.block != first.block or item.row <= first.row:
            continue
        prev = selected[-1]
        horizontal = min(prev.box.x1, item.box.x1) - max(prev.box.x0, item.box.x0)
        if (item.row != prev.row + 1 or not item.text or _PANEL.match(item.text)
                or _CAPTION.match(item.text) or horizontal < 0.35 * min(item.box.width, prev.box.width)
                or abs(item.box.height - first.box.height) > max(1, 0.15 * first.box.height)
                or not 0.55 * prev.box.height <= item.box.y0 - prev.box.y0 <= 1.6 * prev.box.height):
            break
        selected.append(item)
    return selected


def _bounds(lines):
    rect = fitz.Rect(lines[0].box)
    for item in lines[1:]:
        rect |= item.box
    return rect


def _unify_printed_captions(layout, lines):
    """Give a printed caption one layout ID, including the final glyph of each line."""
    import numpy as np

    candidates = [b for b in layout.boxes if layout.names[b.cls] in
                  {"figure_caption", "caption", "caption_hybrid"}]
    for line in lines:
        match = _CAPTION.match(line.text)
        if not match or (match.group(1) or match.group(3)).casefold().startswith(("tab", "表")):
            continue
        printed = _bounds(_caption_lines(line, lines))
        matching = [b for b in candidates
                    if min(_overlap(printed, fitz.Rect(tuple(b.xyxy))),
                           _overlap(fitz.Rect(tuple(b.xyxy)), printed)) >= .88]
        if not matching:
            continue
        # Keep a more generous detector extent. The native parser assigns every
        # glyph to a layout ID; two copies of one box can split a word in half.
        owner = max(matching, key=lambda b: b.conf)
        bounds = printed + (-.5, -.5, .5, .5)
        for box in matching:
            bounds |= fitz.Rect(tuple(box.xyxy))
            candidates.remove(box)
            if box is not owner:
                layout.boxes.remove(box)
        owner.xyxy = np.array(tuple(bounds), dtype=np.float32)


def _external_caption(first, figure, lines):
    """Keep a connected caption paragraph in a single native layout region."""
    left = _caption_lines(first, lines)
    grouped = [_bounds(left)]
    # Some full-width figures have a caption flowing across two narrow columns.
    # Require a grammatical continuation and matched beginning/end baselines,
    # line spacing, text size and gutter. Never bridge the columns with one box.
    if len(left) < 3 or re.search(r"[.!?。！？][’”)]?$", left[-1].text):
        return grouped
    b = grouped[0]
    for right in lines:
        if (right.row != 0 or right.block == first.block or not right.text[:1].islower()
                or not 0 < right.box.x0 - b.x1 < 5 * first.box.height
                or abs(right.box.y0 - b.y0) > 0.35 * first.box.height
                or abs(right.box.height - first.box.height) > 0.12 * first.box.height):
            continue
        rows = _caption_lines(right, lines)
        other = _bounds(rows)
        if (abs(other.y1 - b.y1) <= 0.5 * first.box.height
                and len(rows) == len(left)
                and figure.x0 < b.x0 + first.box.height and other.x1 < figure.x1 + first.box.height):
            grouped.append(other)
            break
    return grouped


def _panel_captions(page, figure, lines):
    candidates = [(m.group(1).lower(), line) for line in lines
                  if (m := _PANEL.match(line.text)) and _overlap(line.box, figure) > 0.9]
    if not candidates:
        return []
    images = [fitz.Rect(img["bbox"]) for img in page.get_image_info()]
    # Vector plots also have separate, typeset subcaptions. Require a peer with
    # a different panel letter on the same row and drawing evidence above each.
    paths = [fitz.Rect(b) for kind, b in page.get_bboxlog() if kind in ("fill-path", "stroke-path")]
    result = []
    for letter, line in candidates:
        b = line.box
        if any(_overlap(b, img) > 0.5 for img in images):
            continue
        above = [img for img in images if img.height > 2 * b.height and
                 0 <= b.y0 - img.y1 <= 1.8 * b.height and
                 min(img.x1, b.x1) - max(img.x0, b.x0) >= 0.5 * min(b.width, img.width)]
        peers = any(other != letter and abs(x.box.y0 - b.y0) < 0.4 * b.height
                    and not x.box.intersects(b) for other, x in candidates)
        plot = fitz.Rect(b.x0, max(figure.y0, b.y0 - 8 * b.height), b.x1, b.y0)
        vector = (peers and plot.height >= 3 * b.height
                  and any(min(p.x1, b.x1) - max(p.x0, b.x0) >= 0.45 * b.width
                          and p.height >= 1.5 * b.height and _overlap(p, figure) > 0.7
                          and -0.2 * b.height <= b.y0 - p.y1 <= 5.5 * b.height for p in paths))
        if above or vector:
            result.extend(_caption_lines(line, lines))
    return result


def _has_artwork(page, figure):
    # Native raster/vector evidence guards a false "figure" detection on ordinary
    # typeset prose. Exclude page-filling backgrounds and single divider rules.
    shapes = []
    for kind, bounds in page.get_bboxlog():
        if kind not in {"fill-image", "fill-shade", "fill-path", "stroke-path"}:
            continue
        box = fitz.Rect(bounds)
        if box.width < 1 or box.height < 1 or _overlap(box, figure) < 0.65:
            continue
        if kind in {"fill-image", "fill-shade"} and min(box.width, box.height) > 8:
            return True
        if box.width >= 6 and box.height >= 6:
            shapes.append(box)
    return (len(shapes) >= 2 and
            (max(p.x0 for p in shapes) >= min(p.x1 for p in shapes)
             or max(p.y0 for p in shapes) >= min(p.y1 for p in shapes)))


def _framed_artwork(page, figure, titles):
    """Recover a typeset title when the detector has cropped a framed diagram."""
    crossing = [title for title in titles if _overlap(title, figure) < 0.9
                and title.x0 >= figure.x0 and title.x1 <= figure.x1
                and min(abs(title.y1 - figure.y0), abs(title.y0 - figure.y1)) <= title.height]
    if not crossing:
        return figure
    panels, outlines = [], []
    for path in page.get_cdrawings():
        if len(path["items"]) != 1 or path["items"][0][0] != "re":
            continue
        box = fitz.Rect(path["rect"])
        if min(_overlap(box, figure), _overlap(figure, box)) < 0.88:
            continue
        if any(abs(a - b) > 24 for a, b in zip(box, figure)):
            continue
        if "f" in path["type"]:
            panels.append(box)
        if "s" in path["type"]:
            outlines.append(box)
    for panel in panels:
        # A native backdrop and a nearly coincident rectangular frame identify
        # the original extent. A nearby heading on plain paper is insufficient.
        matching_titles = [title for title in crossing if panel.contains(title)]
        if any(min(_overlap(panel, edge), _overlap(edge, panel)) >= 0.94
               and any(edge.intersects(title) for title in matching_titles) for edge in outlines):
            return (figure | panel) & page.rect
    return figure


def _regions(page, layout):
    if not any(layout.names[b.cls] in _FIGURE | {"figure_caption", "caption", "caption_hybrid"}
               for b in layout.boxes):
        return [], []
    lines = _source_lines(page)
    _unify_printed_captions(layout, lines)
    detections = [(layout.names[b.cls], float(b.conf), fitz.Rect(tuple(b.xyxy))) for b in layout.boxes]
    figures = [(conf, rect) for name, conf, rect in detections if name in _FIGURE and not rect.is_empty]
    if not figures:
        return [], []
    headings = []
    for line in lines:
        m = _CAPTION.match(line.text)
        if m:
            prefix = (m.group(1) or m.group(3)).casefold()
            headings.append(("table" if prefix.startswith("tab") or prefix == "表" else "figure", line))
    tables = [(conf, box) for name, conf, box in detections if name in _TABLE]
    titles = [box for name, _, box in detections if name == "title"]
    recorded, captions = [], []
    for conf, figure in figures:
        nearby = sorted((_beside(figure, line.box), kind) for kind, line in headings)
        nearest = nearby[0][1] if nearby and nearby[0][0] < float("inf") else None
        if nearest == "table" or (conf < 0.50 and nearest != "figure"):
            continue
        if (nearest is None and not any(name == "figure_caption" and _beside(figure, rect) < float("inf")
                                        for name, _, rect in detections) and not _has_artwork(page, figure)):
            continue
        if any(score >= conf and min(_overlap(figure, table), _overlap(table, figure)) >= 0.7
               for score, table in tables):
            continue
        if nearest == "figure":
            figure = _framed_artwork(page, figure, titles)
        # Preserve neighboring body columns, tables and all explicitly detected
        # captions, including portions erroneously swallowed by the figure box.
        avoid = [box for name, _, box in detections if name in _CAPTION_LAYOUTS]
        avoid.extend(rect for score, rect in tables if score >= conf)
        avoid.extend(box for name, _, box in detections
                     if name in {"text", "plain text", "paragraph", "title", "abstract", "content"}
                     and 0 < _overlap(box, figure) < 0.5)
        extra = []
        for kind, first in headings:
            if kind == "figure" and (_beside(figure, first.box) < float("inf") or first.box.intersects(figure)):
                extra.extend(_external_caption(first, figure, lines))
        extra.extend(item.box for item in _panel_captions(page, figure, lines))
        # A model may identify the caption as plain text and miss its opening
        # line. Keep the whole column under one layout ID, including that line.
        for box in extra:
            region = box + (-0.4, -0.4, 0.4, 0.4)
            if (not any(name in _CAPTION_LAYOUTS and _overlap(box, rect) >= 0.94
                        for name, _, rect in detections) and region not in captions):
                captions.append(region)
            avoid.append(region)
        pieces = [figure]
        for box in avoid:
            pieces = [part for piece in pieces for part in _remainder(piece, box)]
        for piece in pieces:
            # Two detections (e.g. a panel and its parent) may own the same area.
            additions = [piece]
            for claimed in recorded:
                additions = [part for r in additions for part in _remainder(r, claimed)]
            recorded.extend(additions)
    return recorded, captions


def protect_figure_regions(model, by_page, caption_areas=None):
    """Publish non-overlapping protected rectangles and forward captions to Rust."""
    import numpy as np
    from babeldoc.docvision.base_doclayout import YoloBox

    original = model.handle_document

    def with_figures(pages, doc, config, debug):
        for proj, layout in original(pages, doc, config, debug):
            boxes, captions = _regions(doc[proj.page_number], layout)
            by_page[proj.page_number] = [tuple(r) for r in boxes]
            if caption_areas is not None:
                detected = [tuple(float(v) for v in b.xyxy) for b in layout.boxes
                            if layout.names[b.cls] in {"figure_caption", "caption", "caption_hybrid"}]
                caption_areas[proj.page_number] = detected + [tuple(r) for r in captions]
            if boxes or captions:
                layout.names = dict(layout.names) if isinstance(layout.names, dict) else dict(enumerate(layout.names))
                for name, regions in (("protected_figure", boxes), ("figure_caption", captions)):
                    if not regions:
                        continue
                    cls = max(layout.names, default=-1) + 1
                    layout.names[cls] = name
                    layout.boxes.extend(YoloBox(xyxy=np.array(rect, dtype=np.float32),
                                               conf=np.float32(1), cls=np.int64(cls)) for rect in regions)
            yield proj, layout

    model.handle_document = with_figures
    return model
