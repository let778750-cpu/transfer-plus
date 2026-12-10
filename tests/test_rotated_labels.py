"""Conservative recovery of filtered figure text from the original PDF."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import pymupdf as fitz
from rmb import rotated_labels


def document(test):
    doc = test.enterContext(fitz.open())
    doc.new_page(width=360, height=400)
    return doc


def label(page, word, x, y, angle, **kwargs):
    pt = fitz.Point(x, y)
    page.insert_text(
        pt, word, fontsize=kwargs.pop("fontsize", 9), morph=(pt, fitz.Matrix(angle)), **kwargs
    )


def axis(page, y=90):
    page.draw_line((35, y), (260, y), color=(0, 0, 0), width=0.6)


class RotatedLabelsTests(unittest.TestCase):
    def test_visible_punctuation_is_recovered_only_inside_a_confirmed_figure(self):
        src, dst = document(self), document(self)
        label(src[0], "...", 100, 70, -90)
        self.assertEqual(rotated_labels.restore_rotated_labels(src, dst)["restored"], 0)
        report = rotated_labels.restore_rotated_labels(src, dst, figures={0: [(50, 40, 200, 170)]})
        self.assertEqual(report, {"restored": 1, "issues": []})
        self.assertEqual(src[0].get_pixmap().samples, dst[0].get_pixmap().samples)

    def test_translucent_printed_label_keeps_its_original_opacity(self):
        src, dst = document(self), document(self)
        for p in (src[0], dst[0]):
            axis(p)
        label(src[0], "Model 8", 65, 99, 30, fill_opacity=0.6)
        self.assertEqual(rotated_labels.restore_rotated_labels(src, dst), {"restored": 1, "issues": []})
        self.assertEqual(src[0].get_pixmap().samples, dst[0].get_pixmap().samples)

    def test_large_ticks_with_an_axis_are_preserved(self):
        src, dst = document(self), document(self)
        for p in (src[0], dst[0]):
            axis(p)
        label(src[0], "Q1", 70, 110, 30, fontsize=32)
        label(src[0], "Q2", 180, 110, 30, fontsize=32)
        self.assertEqual(rotated_labels.restore_rotated_labels(src, dst), {"restored": 2, "issues": []})
        self.assertEqual(src[0].get_pixmap().samples, dst[0].get_pixmap().samples)

    def test_resized_table_name_and_missing_axis_name_are_distinct_occurrences(self):
        src, dst = document(self), document(self)
        for p in (src[0], dst[0]):
            axis(p)
        label(src[0], "Solver-A", 54, 45, 0, fontsize=10)
        label(dst[0], "Solver-A", 55, 45, 0, fontsize=7)
        label(src[0], "Solver-A", 80, 99, 35)
        self.assertEqual(rotated_labels.restore_rotated_labels(src, dst), {"restored": 1, "issues": []})
        self.assertEqual(dst[0].get_text().splitlines().count("Solver-A"), 2)

    def test_multiple_angles_repeated_labels_and_roundtrip(self):
        src, dst = document(self), document(self)
        for p in (src[0], dst[0]):
            axis(p)
            axis(p, 245)
        # Two chart ticks can have exactly the same text.
        for word, x, y, angle in [
            ("Q1", 55, 100, 28),
            ("Q1", 110, 100, 28),
            ("Run 2", 120, 236, -42),
            ("Group 3", 205, 235, -54),
        ]:
            label(src[0], word, x, y, angle, color=(0.15, 0.2, 0.3))
        label(dst[0], "Q1", 55, 100, 28, color=(0.15, 0.2, 0.3))
        got = rotated_labels.restore_rotated_labels(src, dst)
        self.assertEqual(got, {"restored": 3, "issues": []})
        with fitz.open(stream=dst.tobytes(), filetype="pdf") as reopened:
            self.assertEqual(reopened[0].get_text().splitlines().count("Q1"), 2)
            for clip in (fitz.Rect(32, 63, 246, 133), fitz.Rect(90, 211, 255, 272)):
                for zoom in (1.5, 2):
                    kw = {"matrix": fitz.Matrix(zoom, zoom), "clip": clip}
                    self.assertEqual(
                        src[0].get_pixmap(**kw).samples, reopened[0].get_pixmap(**kw).samples
                    )
            self.assertEqual(
                rotated_labels.restore_rotated_labels(src, reopened), {"restored": 0, "issues": []}
            )

    def test_single_chart_label_and_rotated_cropped_page(self):
        src, dst = document(self), document(self)
        for p in (src[0], dst[0]):
            axis(p)
        label(src[0], "Solo 4", 57, 99, 42)
        for p in (src[0], dst[0]):
            p.set_cropbox(fitz.Rect(8, 9, 320, 390))
            p.set_rotation(90)
        got = rotated_labels.restore_rotated_labels(src, dst)
        self.assertEqual(got, {"restored": 1, "issues": []})
        self.assertEqual((src[0].rotation, dst[0].rotation), (90, 90))
        self.assertIn("Solo 4", dst[0].get_text())
        self.assertEqual(src[0].get_pixmap().samples, dst[0].get_pixmap().samples)

    def test_conflicts_already_moved_and_unanchored_get_page_numbers(self):
        src, dst = document(self), document(self)
        for p in (src[0], dst[0]):
            axis(p)
        label(src[0], "Case 7", 65, 100, 39)
        label(dst[0], "Case 7", 66, 175, 39)
        label(src[0], "Case 8", 145, 100, 39)
        dst[0].draw_rect(fitz.Rect(143, 76, 173, 106), color=(0.5, 0.5, 0.5), fill=(0.5, 0.5, 0.5))
        label(src[0], "Isolated", 75, 270, 16)
        before = dst[0].get_pixmap().samples
        got = rotated_labels.restore_rotated_labels(src, dst)
        self.assertEqual(got["restored"], 0)
        self.assertEqual(sum(i["count"] for i in got["issues"]), 3)
        self.assertTrue(
            all(i["page"] == 1 and i["type"] == "rotated_label_review" for i in got["issues"])
        )
        self.assertEqual(dst[0].get_pixmap().samples, before)

    def test_background_art_horizontal_hidden_and_large_text_are_never_grafted(self):
        src, dst = document(self), document(self)
        for p in (src[0], dst[0]):
            axis(p)
        src[0].draw_rect(fitz.Rect(250, 205, 290, 244), fill=(0.4, 0.1, 0.2))
        src[0].insert_text((50, 180), "Ordinary paper text")
        label(src[0], "DRAFT", 120, 300, 45, fontsize=48)
        label(src[0], "Invisible", 44, 245, 30, render_mode=3)
        label(src[0], "Trial 4", 60, 99, 32)
        got = rotated_labels.restore_rotated_labels(src, dst)
        self.assertEqual(got, {"restored": 1, "issues": []})
        self.assertEqual(dst[0].get_text().strip(), "Trial 4")
        self.assertEqual(len(dst[0].get_drawings()), 1)
        self.assertFalse(dst[0].get_image_info())

    def test_recoverable_filter_error_and_cancellation(self):
        src, dst = document(self), document(self)
        for p in (src[0], dst[0]):
            axis(p)
        label(src[0], "Seed 3", 50, 100, 32)
        with patch.object(
            rotated_labels, "_text_layer", side_effect=ValueError("unsupported geometry")
        ):
            got = rotated_labels.restore_rotated_labels(src, dst)
        self.assertEqual(got["issues"][0]["reason"], "rotated_label_unverified")
        self.assertFalse(dst[0].get_text())

        def cancelled():
            raise RuntimeError("cancelled")

        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            rotated_labels.restore_rotated_labels(src, dst, cancelled)


if __name__ == "__main__":
    unittest.main()
