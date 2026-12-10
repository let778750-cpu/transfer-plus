"""Check protected artwork after the final PDF has been saved and reopened."""
import re
import unicodedata

import cv2
import numpy as np
import pymupdf as fitz


def _pixels(page, box, scale):
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=box,
                          colorspace=fitz.csRGB, alpha=False, annots=False)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)


def _changed(a, b):
    if a.shape != b.shape or not a.size:
        return True
    if np.array_equal(a, b):
        return False
    # A re-emitted vector can shift by a fraction of a pixel. Look for visible
    # ink/colour outside both local rendering envelopes, in either direction.
    def novel(x, y):
        local_min = cv2.erode(y, None).astype(np.int16)
        local_max = cv2.dilate(y, None).astype(np.int16)
        return ((x < local_min - 30) | (x > local_max + 30)).any(axis=2)
    mask = novel(a, b) | novel(b, a)
    return np.count_nonzero(mask) >= 4


def figure_boxes_on_page(page, boxes):
    # BabelDOC resets the MediaBox lower-left to (0, 0) and clears the CropBox
    # during detection. Its top edge keeps the original MediaBox upper y.
    offset = page.cropbox_position
    return [fitz.Rect(rect.tl - offset, rect.br - offset) for rect in map(fitz.Rect, boxes)]


def _panel_lines(page):
    flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
    for block in page.get_text("dict", flags=flags)["blocks"]:
        for line in block.get("lines", []):
            text = unicodedata.normalize("NFKC", "".join(s["text"] for s in line["spans"]))
            marker = re.match(r"^\s*\(([A-Za-z])\)\s*\S", text)
            if marker and line["dir"][0] > .98:
                yield marker[1].lower(), fitz.Rect(line["bbox"])


def _translated_panel_bounds(source, output, captions):
    verified = figure_boxes_on_page(source, captions)
    if not verified:
        return []
    translated = list(_panel_lines(output))
    pairs = []
    for letter, box in _panel_lines(source):
        if not any((b + (-1,-1,1,1)).contains(box) for b in verified):
            continue
        matches = [r for k, r in translated if k == letter
                   and min(r.x1, box.x1) - max(r.x0, box.x0) > .35 * min(r.width, box.width)
                   and abs(r.y0 - box.y0) < box.height]
        if len(matches) == 1:
            pairs.append(matches[0] * output.rotation_matrix)
    return pairs


def audit_figure_page(source, output, boxes, captions=()):
    if not boxes:
        return []
    # Detection coordinates refer to the normalized MediaBox. The native
    # renderer verifies final page geometry separately. Never compare unrelated
    # crops when a custom CropBox cannot be mapped back unambiguously.
    number = source.number + 1
    if (source.mediabox != output.mediabox or source.cropbox != output.cropbox
            or source.rotation != output.rotation):
        return [{"type": "figure_artwork_review", "page": number, "reason": "figure_coordinates_changed"}]
    rotation = source.rotation_matrix
    issues = []
    panel_bounds = None
    for rect in figure_boxes_on_page(source, boxes):
        rect = rect * rotation & source.rect
        if rect.is_empty:
            continue
        scale = min(1.5, (2_000_000 / rect.get_area()) ** 0.5)
        a, b = (_pixels(page, rect, scale) for page in (source, output))
        if np.array_equal(a, b):
            continue
        if captions:
            if panel_bounds is None:
                panel_bounds = _translated_panel_bounds(source, output, captions)
            matrix = fitz.Matrix(scale, scale)
            crop = (rect * matrix).irect
            b = b.copy()
            for line in panel_bounds:
                # A separately typeset Chinese caption can be slightly taller.
                # Exempt only its located glyph region on blank source paper.
                # A changed curve, tick or coloured cell is still checked.
                area = ((line + (-.5,-.5,.5,.5)) * matrix).irect & crop
                if area.is_empty:
                    continue
                pos = np.s_[area.y0-crop.y0:area.y1-crop.y0, area.x0-crop.x0:area.x1-crop.x0]
                paper = np.min(a[pos], axis=2) >= 248
                b[pos][paper] = a[pos][paper]
        if _changed(a, b):
            issues.append({"type": "figure_artwork_review", "page": number,
                           "reason": "figure_pixels_changed", "region": list(rect)})
    return issues

def _ink(page, box=None):
    from collections import Counter
    ink = Counter()
    flags = fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES
    for block in page.get_text("rawdict", flags=flags)["blocks"]:
        for line in block.get("lines", ()):
            for span in line["spans"]:
                for glyph in span["chars"]:
                    if (glyph["c"].isspace() or glyph.get("synthetic")
                            or box is not None and not box.contains(fitz.Point(glyph["origin"]))):
                        continue
                    x, y = glyph["origin"]
                    ink[(glyph["c"], round(x, 1), round(y, 1))] += 1
    return ink


def _safe_to_cover(source, target, rect):
    # A translated caption or body line that has flowed into the chart must
    # remain visible. Only replace existing glyphs witnessed at the same place.
    original = _ink(source, rect)
    for (ch, x, y), count in _ink(target, rect).items():
        if original[ch, x, y] >= count:
            continue
        if not any(original[ch, round(x + dx, 1), round(y + dy, 1)] >= count
                   for dx in (-.1, 0, .1) for dy in (-.1, 0, .1)):
            return False
    return True


def _white_underlay(rect, source, target, scale):
    # A fractional white rectangle can leave the old border showing through
    # its antialiased edge. Align only the white paint to the comparison grid.
    matrix = fitz.Matrix(scale, scale)
    aligned = fitz.Rect((rect * matrix).irect) * ~matrix & source.rect
    if rect == aligned:
        return rect
    fine = fitz.Matrix(2 * scale, 2 * scale)
    outer, inner = (aligned * fine).irect, (rect * fine).irect
    for page in (source, target):
        pixels = _pixels(page, aligned, 2 * scale)
        x0, x1 = inner.x0 - outer.x0, inner.x1 - outer.x0
        y0, y1 = inner.y0 - outer.y0, inner.y1 - outer.y0
        margins = (pixels[:y0], pixels[y1:], pixels[:, :x0], pixels[:, x1:])
        if any(np.any(strip != 255) for strip in margins):
            return rect
    return aligned


def recover_figure_artwork(original, result, figures, check):
    """Graft verified original vectors for changed interiors on matching pages."""
    from contextlib import ExitStack
    repaired = 0
    for number, boxes in figures.items():
        check()
        if not boxes:
            continue
        source, target = original[number], result[number]
        # A custom page transform needs its own verified mapping for grafting.
        if (source.rotation or target.rotation or source.rect != source.cropbox
                or source.rect != source.mediabox or target.rect != source.rect
                or target.rect != target.mediabox or target.rect != target.cropbox):
            continue
        scale = min(1.5, (4_000_000 / source.rect.get_area()) ** .5)
        changed = []
        for box in boxes:
            rect = fitz.Rect(box) & source.rect
            if not rect.is_empty:
                a, b = (_pixels(page, rect, scale).astype(np.int16) for page in (source, target))
                if a.size and np.max(np.abs(a-b)) > 18 and _safe_to_cover(source, target, rect):
                    changed.append(rect)
        if not changed:
            continue
        with ExitStack() as stack:
            scratch = stack.enter_context(fitz.open())
            scratch.insert_pdf(result, from_page=number, to_page=number, links=False, annots=False, widgets=False)
            stage = scratch[0]
            for rect in changed:
                stage.add_redact_annot(rect, fill=False, cross_out=False)
            # Use a scratch page free of reader annotations. Remove existing
            # glyphs so selecting or copying the figure text never duplicates it.
            stage.apply_redactions(images=0, graphics=0)
            for rect in changed:
                cropped = stack.enter_context(fitz.open())
                cropped.insert_pdf(original, from_page=number, to_page=number,
                                   links=False, annots=False, widgets=False)
                cropped[0].clip_to_rect(rect)
                backing = _white_underlay(rect, source, target, scale)
                stage.draw_rect(backing, color=None, fill=(1, 1, 1), width=0)
                stage.show_pdf_page(rect, cropped, 0, clip=rect)
            # Verify the whole resulting page against the two actual inputs.
            # A redaction crossing the region boundary or a broken clipping
            # path rejects the entire page-level edit.
            expected = _pixels(target, target.rect, scale).copy()
            original_pixels = _pixels(source, source.rect, scale)
            expected_ink = _ink(target)
            for rect in changed:
                bounds = (rect * fitz.Matrix(scale, scale)).irect
                area = np.s_[bounds.y0:bounds.y1, bounds.x0:bounds.x1]
                expected[area] = original_pixels[area]
                expected_ink.subtract(_ink(target, rect))
                expected_ink.update(_ink(source, rect))
            actual = _pixels(stage, stage.rect, scale)
            if (actual.shape != expected.shape or np.max(np.abs(actual.astype(np.int16) - expected)) > 12
                    or +expected_ink != _ink(stage)):
                continue
            # Keep the original page object, destinations, links and annotations.
            # Only the verified drawing stream and its resources come from the
            # staged page. All source text outside the figure was clipped away.
            result.insert_pdf(scratch, links=False, annots=False, widgets=False)
            appended = result[-1].xref
            target_xref = result.page_xref(number)
            for key in ("Resources", "Contents"):
                result.xref_set_key(target_xref, key, result.xref_get_key(appended, key)[1])
            result.delete_page(-1)
            repaired += len(changed)
    return repaired
