"""Synthetic regressions for source-side math protection."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pymupdf
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from rmb import pdf_math as guard


def glyph(text, x, y, width=4, gid=1):
    return (ord(text), gid, (x, y), (x, y - 7, x + width, y + 2))


def frame(chars):
    box = pymupdf.Rect(0, 0, 200, 200)
    return SimpleNamespace(
        rect=box,
        get_texttrace=lambda: [{"font": "mathFace", "size": 10, "chars": chars}],
        get_drawings=lambda: [
            {"rect": pymupdf.Rect(30, 45, 50, 45.3), "items": [("re",)]},
            {"rect": pymupdf.Rect(31, 53, 49, 53.4), "items": [("re",)]},
        ],
    )


class MathGuardTests(unittest.TestCase):
    def test_right_side_decimal_stays_in_formula_but_prose_period_stays_out(self):
        row = [glyph(c, 10 + 4 * i, 50) for i, c in enumerate("2.75")]
        row.extend(glyph(c, 60 + 4 * i, 50) for i, c in enumerate("=1.25."))
        self.assertEqual(guard._numeric_tail(row, 26, 58, 10), (10, 80))

    def test_geometric_anchor_requires_digits_on_both_sides_of_fraction(self):
        gs = [glyph("�", 20, 45.3, width=10, gid=7), glyph("4", 37, 50), glyph("9", 37, 60)]
        results, count = guard._fractional_radicals(frame(gs))
        self.assertEqual(len(results), 1)
        self.assertEqual(count["mathFace", 7], 1)
        results, _ = guard._fractional_radicals(frame(gs[:-1]))
        self.assertEqual(results, [])

    def test_reused_unknown_glyph_in_ordinary_content_does_not_authorize_mapping(self):
        gs = [
            glyph("�", 20, 45.3, width=10, gid=7),
            glyph("4", 37, 50),
            glyph("9", 37, 60),
            glyph("�", 95, 130, width=10, gid=7),
        ]
        page = frame(gs)
        groups, total = guard._fractional_radicals(page)
        page.get_fonts = lambda full: [(12, "cff", "Type1", "ABCDEF+mathFace", "F1", "Custom", 0)]
        maps, boxes = guard._confirmed_font_codes(page, groups, total, {"pdf_character": []}, None)
        self.assertFalse(maps)
        self.assertEqual(boxes, [])

    def test_respects_declared_encoding_and_does_not_inspect_rotated_page_geometry(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "source.pdf"
            with pymupdf.open() as doc:
                p = doc.new_page()
                f = p.insert_font(fontname="symb")
                p.insert_text((70, 100), "a", fontname="symb")
                doc.xref_set_key(f, "Encoding", "/WinAnsiEncoding")
                p.set_rotation(90)
                doc.save(src)
            with patch.object(guard, "_fractional_radicals", side_effect=AssertionError):
                self.assertEqual(guard.prepare_math(src, root / "unused.pdf"), (src, {}))


if __name__ == "__main__":
    unittest.main()
