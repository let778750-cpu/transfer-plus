"""Restore visible oblique figure labels which the native PDF parser filters.

The transparent overlay contains the original PDF text operators and fonts.
Only add it when the source pixels corroborate the original glyphs and the
destination has a clear surface. Uncertain cases belong in the review report.
"""

from collections import Counter, defaultdict
from contextlib import ExitStack
from dataclasses import dataclass
import unicodedata


import pymupdf as fitz


@dataclass
class Label:
    text: str
    quad: object
    direction: tuple
    size: float
    origins: list


def _labels(page, figures=()):
    flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES

    def angled(line):
        dx, dy = line["dir"]
        # The native parser accepts horizontal and upwards vertical baselines.
        return dx < -0.002 or (abs(dy) > 0.002 and abs(dx) > 0.002) or dy > 0.002

    data = page.get_text("dict", flags=flags)
    if not any(angled(line) for block in data["blocks"] for line in block.get("lines", ())):
        return []
    result = []
    for block in page.get_text("rawdict", flags=flags)["blocks"]:
        for line in block.get("lines", ()):
            if not angled(line):
                continue
            spans = line["spans"]
            chars = [ch for span in spans for ch in span["chars"]]
            text = "".join(c["c"] for c in chars).strip()
            size = max(s["size"] for s in spans)
            if (
                not text
                or (not any(ch.isalnum() or unicodedata.category(ch) == "Sm" for ch in text)
                    and not any(rect.contains(fitz.Rect(line["bbox"])) for rect in figures))
                or size <= 0
                or any(s.get("alpha", 255) == 0 or not s.get("char_flags", 24) & 24 for s in spans)
            ):
                continue
            quad = fitz.recover_line_quad(line)
            if not quad.is_convex or quad.rect.is_empty or not page.rect.contains(quad.rect):
                continue
            result.append(
                Label(
                    text,
                    quad,
                    line["dir"],
                    size,
                    [ch["origin"] for ch in chars if not ch.get("synthetic")],
                )
            )
    return result


def _anchored(label, labels, graphics, bounds):
    rect = label.quad.rect
    near = rect + (-label.size, -label.size, label.size, label.size)
    for kind, box in graphics:
        if kind not in ("stroke-path", "fill-path", "fill-image", "fill-shade"):
            continue
        area = fitz.Rect(box)
        if area.get_area() < bounds.get_area() * 0.8 and near.intersects(area):
            return True
    # Multiple short, parallel labels whose ends align on a horizontal or
    # vertical axis also occur in plots built entirely from text.
    for other in labels:
        if (
            other is label
            or max(abs(a - b) for a, b in zip(label.direction, other.direction)) > 0.02
        ):
            continue
        a = rect
        b = other.quad.rect
        same_edge = min(abs(x - y) for x, y in zip(a, b)) < label.size * 0.55
        gap = abs((a.tl + a.br - b.tl - b.br) / 2)
        if same_edge and label.size < gap < 12 * label.size:
            return True
    return False


def _at_axis(label, graphics):
    # A large diagonal block can be a watermark. Only consider it a figure
    # label when one of its ends sits next to a thin horizontal/vertical rule.
    ends = label.origins[:1] + label.origins[-1:]
    radius = label.size * 0.8
    for kind, box in graphics:
        if kind != "stroke-path":
            continue
        rect = fitz.Rect(box)
        if min(rect.width, rect.height) > 3 or max(rect.width, rect.height) < 2 * label.size:
            continue
        if any((rect + (-radius, -radius, radius, radius)).contains(fitz.Point(pt)) for pt in ends):
            return True
    return False


def _text_layer(page, labels, stack, *, background=False):
    """Keep original text at selected glyph origins, even inside nested forms."""
    layer = stack.enter_context(fitz.open())
    layer.insert_pdf(
        page.parent,
        from_page=page.number,
        to_page=page.number,
        links=False,
        annots=False,
        widgets=False,
    )
    p = layer[0]
    tf = p.transformation_matrix
    cells = defaultdict(list)
    for label in labels:
        for x, y in label.origins:
            cells[round(x), round(y)].append((x, y))

    class Glyphs(fitz.mupdf.PdfSanitizeFilterOptions2):
        def __init__(self):
            super().__init__()
            if not background:
                self.use_virtual_culler()
            self.use_virtual_text_filter()

        def culler(self, ctx, box, kind):
            # Preserve clip-only paths and glyphs; exclude images, shading
            # and all painted paths. Validate the result before grafting it.
            return int(kind not in (fitz.mupdf.FZ_CULL_CLIP_PATH_DROP, fitz.mupdf.FZ_CULL_GLYPH))

        def text_filter(self, ctx, unicode_buffer, length, text_matrix, ctm, box):
            px = text_matrix.e * ctm.a + text_matrix.f * ctm.c + ctm.e
            py = text_matrix.e * ctm.b + text_matrix.f * ctm.d + ctm.f
            x = px * tf.a + py * tf.c + tf.e
            y = px * tf.b + py * tf.d + tf.f
            # At most four integer buckets when the origin falls near a
            # rounding boundary; the 0.025pt tolerance is far below one glyph.
            for i in range(round(x - 0.025), round(x + 0.025) + 1):
                for j in range(round(y - 0.025), round(y + 0.025) + 1):
                    if any(
                        abs(x - a) < 0.025 and abs(y - b) < 0.025 for a, b in cells.get((i, j), ())
                    ):
                        return int(background)
            return int(not background)

    glyphs = Glyphs()
    opts = fitz._make_PdfFilterOptions(recurse=1, instance_forms=1, sanitize=1, sopts=glyphs)
    native = p._pdf_page()
    fitz.mupdf.pdf_filter_page_contents(native.doc(), native, opts)
    if background:
        return layer
    # Reject any retained paint or text not accounted for by the candidate
    # list. In particular, overlapping glyphs may have identical origins.
    if any(kind != "fill-text" and kind != "stroke-text" for kind, box in p.get_bboxlog()):
        return None

    def signature(label):
        return (label.text, len(label.origins), tuple(round(x, 1) for x in label.origins[0]))

    extracted = _labels(p, [label.quad.rect + (-0.03, -0.03, 0.03, 0.03) for label in labels])
    if any(not line.origins for line in labels + extracted):
        return None
    if Counter(map(signature, labels)) != Counter(map(signature, extracted)):
        return None
    # Reject unexpected horizontal/vertical text as well.
    if "".join(p.get_text().split()) != "".join("".join(line.text.split()) for line in extracted):
        return None
    return layer


def _pixel_decision(label, source, target, overlay, source_background):
    """Compare only ink of this line, excluding adjacent rotated labels."""
    import numpy as np
    from PIL import Image, ImageDraw

    scale = 3
    rect = label.quad.rect + (-1, -1, 1, 1)
    if rect.get_area() * scale**2 > 4_000_000:
        return "rotated_label_unverified"

    def render(display, alpha):
        pix = display.get_pixmap(
            matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, clip=rect, alpha=alpha
        )
        array = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        return array, pix.x, pix.y

    src, x, y = render(source, False)
    dst, _, _ = render(target, False)
    layer, _, _ = render(overlay, True)
    if src.shape != dst.shape or src.shape[:2] != layer.shape[:2]:
        return "rotated_label_unverified"
    quad = label.quad
    region = Image.new("L", (src.shape[1], src.shape[0]))
    ImageDraw.Draw(region).polygon(
        [(p.x * scale - x, p.y * scale - y) for p in (quad.ul, quad.ur, quad.lr, quad.ll)], fill=255
    )
    mask = (layer[:, :, 3] >= 35) & (np.asarray(region) != 0)
    if mask.sum() < 5:
        return "rotated_label_unverified"
    original = src[mask].astype(np.int16)
    current = dst[mask].astype(np.int16)
    rgba = layer[mask].astype(np.int32)
    if np.mean(np.max(np.abs(original - current), axis=1) <= 8) >= 0.995:
        return "present"
    # A uniform surface is easy to verify. If a tick crosses a curve or
    # a coloured bar, compare the receiving pixels to the source drawing
    # with the glyphs removed; never paint over unrelated new content.
    if np.max(np.abs(current - np.median(current, axis=0))) > 8:
        background, _, _ = render(source_background(), False)
        if np.max(np.abs(background[mask].astype(np.int16) - current)) > 8:
            return "rotated_label_conflict"
    predicted = rgba[:, :3] + ((255 - rgba[:, 3:]) * current + 127) // 255
    matches = np.max(np.abs(predicted - original), axis=1) <= 12
    if np.mean(matches) < 0.98:
        return "rotated_label_unverified"
    return "restore"


def _unrotated(page, stack):
    if not page.rotation:
        return page
    clone = stack.enter_context(fitz.open())
    clone.insert_pdf(
        page.parent,
        from_page=page.number,
        to_page=page.number,
        links=False,
        annots=False,
        widgets=False,
    )
    view = clone[0]
    view.set_rotation(0)
    return view


# A malformed whole PDF, I/O error, or failed commit should still fail the
# job. Only degrade an isolated, unsupported reconstruction to manual review.
_UNSUPPORTED = (
    fitz.mupdf.FzErrorArgument,
    fitz.mupdf.FzErrorUnsupported,
    fitz.mupdf.FzErrorSyntax,
    ValueError,
    NotImplementedError,
)


def _try_layer(page, labels, stack):
    try:
        return _text_layer(page, labels, stack)
    except _UNSUPPORTED:
        return None


def _lines(page):
    flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
    return [
        ("".join(s["text"] for s in line["spans"]).strip(), fitz.recover_line_quad(line))
        for block in page.get_text("dict", flags=flags)["blocks"]
        for line in block.get("lines", ())
        if any(s.get("alpha", 255) > 0 and s.get("char_flags", 24) & 24 for s in line["spans"])
    ]


def _near(a, b):
    if abs(a.ul - b.ul) < 1 and abs(a.lr - b.lr) < 1:
        return True
    # A table and its chart may both name the same system. The engine can
    # resize the horizontal table cell without moving the chart occurrence.
    if any(q.ur.x <= q.ul.x or abs(q.ur.y - q.ul.y) > 0.1 for q in (a, b)):
        return False
    x, y = a.rect, b.rect
    if x.is_empty or y.is_empty:
        return False
    overlap = (x & y).get_area() / min(x.get_area(), y.get_area())
    height = max(x.height, y.height)
    return (overlap >= 0.85 and min(x.height, y.height) >= height * 0.55
            and abs((x.y0 + x.y1) - (y.y0 + y.y1)) <= height * 0.65
            and min(abs(x.x0 - y.x0), abs(x.x1 - y.x1)) <= height * 0.5)


def _overlap(a, b):
    # Intersect the two oriented text boxes, not their overlapping AABBs.
    if not a.rect.intersects(b.rect):
        return False
    for edge in (a.ur - a.ul, a.ll - a.ul, b.ur - b.ul, b.ll - b.ul):
        length = abs(edge)
        if not length:
            return False
        nx, ny = -edge.y / length, edge.x / length
        p = [point.x * nx + point.y * ny for point in a]
        q = [point.x * nx + point.y * ny for point in b]
        if min(max(p), max(q)) - max(min(p), min(q)) <= 0.3:
            return False
    return True


def _page_result(source, target, output, labels, stack, figures):
    if target.rect != source.rect:
        return 0, {"rotated_label_unlocated": labels}
    layer = _try_layer(source, labels, stack)
    if layer is None:
        return 0, {"rotated_label_unverified": labels}

    graphics = source.get_bboxlog()
    source_lines = _lines(source)
    target_lines = _lines(target)
    # Match each surviving occurrence at most once. An unexplained target
    # occurrence could be a relocated label and must go to review.
    candidates = {label.text for label in labels}
    originals = defaultdict(list)
    for text, quad in source_lines:
        if text in candidates:
            originals[text].append(quad)
    matched = set()
    unlocated = set()
    for text, quad in target_lines:
        if text in candidates:
            possible = [i for i, sq in enumerate(originals[text]) if _near(sq, quad)]
            if len(possible) == 1 and (text, possible[0]) not in matched:
                matched.add((text, possible[0]))
            else:
                unlocated.add(text)
    views = [p.get_displaylist(annots=False) for p in (source, target, layer[0])]
    backdrop = None

    def source_background():
        nonlocal backdrop
        if backdrop is None:
            backdrop = _text_layer(source, labels, stack, background=True)[0].get_displaylist(
                annots=False
            )
        return backdrop

    accepted = []
    failures = defaultdict(list)
    for label in labels:
        try:
            decision = _pixel_decision(label, *views, source_background)
        except _UNSUPPORTED:
            decision = "rotated_label_unverified"
        if decision == "present":
            continue
        if decision == "restore":
            if not any(rect.contains(label.quad.rect) for rect in figures) and not _anchored(label, labels, graphics, source.rect):
                decision = "rotated_label_unlocated"
            elif any(_overlap(label.quad, quad) for _, quad in target_lines):
                decision = "rotated_label_conflict"
            elif label.text in unlocated:
                # This occurrence could already have been moved by layout.
                decision = "rotated_label_unlocated"
        if decision == "restore":
            accepted.append(label)
        else:
            failures[decision].append(label)
    if not accepted:
        return 0, failures
    if len(accepted) != len(labels):
        layer = _try_layer(source, accepted, stack)
    if layer is None:
        failures["rotated_label_unverified"].extend(accepted)
        return 0, failures
    rotation = output.rotation
    try:
        if rotation:
            output.set_rotation(0)
        output.show_pdf_page(output.rect, layer, 0)
    finally:
        if rotation:
            output.set_rotation(rotation)
    return len(accepted), failures


def restore_rotated_labels(source_doc, translated_doc, check=None, figures=None):
    """Patch an open output Document before saving; return page-located findings."""
    if len(source_doc) != len(translated_doc):
        raise ValueError("rotated_label_page_count_mismatch")
    result = {"restored": 0, "issues": []}
    for number, source_page in enumerate(source_doc):
        if check is not None:
            check()
        with ExitStack() as stack:
            source = _unrotated(source_page, stack)
            from .figure_artwork import figure_boxes_on_page
            regions = figure_boxes_on_page(source, (figures or {}).get(number, ()))
            labels = _labels(source, regions)
            if any(label.size > 26 or len(label.text) > 96 or len(label.text.split()) > 10 for label in labels):
                graphics = source.get_bboxlog()
                labels = [label for label in labels
                          if (label.size <= 26 and len(label.text) <= 96 and len(label.text.split()) <= 10)
                          or _at_axis(label, graphics)]
            if not labels:
                continue
            output = translated_doc[number]
            target = _unrotated(output, stack)
            restored, failures = _page_result(source, target, output, labels, stack, regions)
            result["restored"] += restored
            for reason, group in failures.items():
                names = list(dict.fromkeys(label.text for label in group))
                result["issues"].append(
                    {
                        "type": "rotated_label_review",
                        "page": number + 1,
                        "reason": reason,
                        "excerpt": " · ".join(names)[:200],
                        "count": len(group),
                    }
                )
    return result
