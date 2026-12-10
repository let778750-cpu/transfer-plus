"""Regression for the production figure / caption arbitration before translation."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from rmb.figure_regions import _regions, protect_figure_regions


def layout(*boxes):
    return SimpleNamespace(names={i: name for i, (name, _, _) in enumerate(boxes)},
                           boxes=[SimpleNamespace(cls=i, conf=c, xyxy=rect)
                                  for i, (_, c, rect) in enumerate(boxes)])


class FigureRegionTests(unittest.TestCase):
    def setUp(self):
        self.doc = self.enterContext(fitz.open())
        self.page = self.doc.new_page(width=400, height=420)

    def test_printed_caption_confirms_low_confidence_panel(self):
        self.page.insert_text((50, 225), "Fig. S2: Line A illustrates the response.", fontsize=9)
        self.page.insert_text((245, 90), "Figure 4 shows the outcome.", fontsize=8)
        result = layout(("figure", .33, [45, 84, 175, 209]), ("figure", .31, [240, 100, 345, 208]))
        figures, _ = _regions(self.page, result)
        self.assertEqual(figures, [fitz.Rect(45, 84, 175, 209)])

    def test_competing_table_and_real_table_caption_stay_out_of_figures(self):
        self.page.insert_text((45, 92), "Table 3: Comparison across settings.", fontsize=10)
        box = [40, 101, 285, 198]
        result = layout(("figure", .32, box), ("table", .67, box), ("figure_caption", .48, [35, 76, 289, 96]))
        self.assertEqual(_regions(self.page, result), ([], []))

    def test_caption_table_and_crossing_body_column_are_excluded(self):
        result = layout(("figure", .78, [40, 100, 248, 260]),
                        ("figure_caption", .83, [42, 247, 236, 270]),
                        ("plain text", .91, [235, 110, 379, 258]),
                        ("table", .92, [65, 143, 148, 174]))
        figures, _ = _regions(self.page, result)
        for pt in [(80, 253), (239, 172), (80, 160)]:
            self.assertFalse(any(box.contains(fitz.Point(*pt)) for box in figures))
        self.assertTrue(any(box.contains(fitz.Point(152, 180)) for box in figures))

    def test_separate_subcaptions_and_embedded_panel_marks(self):
        # Two typeset captions lie below the two vector panels. The line inside
        # the panel is an original annotation despite its matching "(x)" syntax.
        self.page.draw_rect((40, 54, 170, 139), color=(0, 0, 0))
        self.page.draw_rect((192, 54, 333, 139), color=(0, 0, 0))
        self.page.insert_text((51, 73), "(x) Internal annotation", fontsize=8)
        self.page.insert_text((54, 156), "(a) Results during the first run", fontsize=8)
        self.page.insert_text((196, 156), "(b) Results during the second run", fontsize=8)
        boxes, captions = _regions(self.page, layout(("figure", .96, [37, 44, 351, 162])))
        self.assertEqual(len(captions), 2)
        self.assertTrue(any(q.contains(fitz.Point(65, 71)) for q in boxes))
        for pt in ((70, 154), (204, 154)):
            self.assertTrue(any(q.contains(fitz.Point(*pt)) for q in captions))
            self.assertFalse(any(q.contains(fitz.Point(*pt)) for q in boxes))

    def test_multiline_caption_promoted_even_if_detector_misses_its_first_line(self):
        self.page.insert_text((44, 215), "Figure 1: Relative amounts and units\nfor the first group with error bars.", fontsize=8)
        self.page.insert_text((44, 258), "Discussion of unrelated results starts here.", fontsize=10)
        result = layout(("figure", .86, [40, 44, 257, 201]), ("plain text", .64, [42, 217, 253, 230]))
        _, captions = _regions(self.page, result)
        self.assertEqual(len(captions), 1)
        self.assertTrue(captions[0].contains(fitz.Point(60, 213)))
        self.assertTrue(captions[0].contains(fitz.Point(60, 222)))
        self.assertFalse(captions[0].contains(fitz.Point(60, 255)))

    def test_body_alone_does_not_confirm_a_lone_figure_prediction(self):
        self.page.insert_text((55, 120), "An ordinary paragraph with a reported difference.", fontsize=10)
        self.assertEqual(_regions(self.page, layout(("figure", .91, [40, 98, 300, 190]))), ([], []))

    def test_duplicate_caption_predictions_cannot_split_the_last_letter(self):
        self.page.insert_text((40, 230), "Figure 2: Relations among the research topics addressed\nusing the two methods.", fontsize=9)
        lines = self.page.get_text("dict")["blocks"][0]["lines"]
        printed = fitz.Rect(lines[0]["bbox"]) | fitz.Rect(lines[1]["bbox"])
        left = printed + (-1, -1, -2.4, 1)
        right = printed + (-1, -1, .2, 1)
        result = layout(("figure", .87, [38,70,310,215]), ("figure_caption", .91, left),
                        ("figure_caption", .85, right), ("figure_caption", .73, [45,275,310,287]))
        _regions(self.page, result)
        captions = [fitz.Rect(tuple(b.xyxy)) for b in result.boxes if result.names[b.cls] == "figure_caption"]
        self.assertEqual(len(captions), 2)
        self.assertTrue(captions[0].contains(printed))
        self.assertEqual(captions[1], fitz.Rect(45,275,310,287))

    def test_cropped_diagram_title_belongs_to_its_native_framed_panel(self):
        self.page.insert_text((140, 80), "Search and rerank", fontsize=9)
        self.page.insert_text((58, 280), "Figure 4: Two-stage information retrieval.", fontsize=9)
        layout_boxes = layout(("figure", .91, [46, 78, 344, 260]),
                              ("title", .90, [140, 70, 230, 82]))
        # Without the drawn frame the nearby heading must stay translatable.
        figures, _ = _regions(self.page, layout_boxes)
        self.assertFalse(any(q.contains(fitz.Point(156, 74)) for q in figures))
        self.page.draw_rect((42, 66, 348, 262), color=None, fill=(.94, .94, .94), overlay=False)
        self.page.draw_rect((44, 73, 346, 260), color=(0, 0, 0))
        figures, _ = _regions(self.page, layout_boxes)
        self.assertTrue(any(q.contains(fitz.Rect(140, 70, 230, 82)) for q in figures))
        self.assertFalse(any(q.contains(fitz.Point(87, 278)) for q in figures))

    def test_document_wrapper_publishes_native_class_and_keeps_detector_object(self):
        raw = layout(("figure", .91, [45, 80, 240, 220]), ("figure_caption", .78, [50, 224, 231, 240]))
        model = SimpleNamespace(handle_document=lambda *_: iter([(SimpleNamespace(page_number=0), raw)]))
        checked = {}
        self.assertIs(protect_figure_regions(model, checked), model)
        actual = list(model.handle_document(None, self.doc, None, None))[0][1]
        self.assertEqual(checked[0], [(45, 80, 240, 220)])
        self.assertEqual(actual.names[actual.boxes[-1].cls], "protected_figure")
        self.assertEqual(actual.names[actual.boxes[1].cls], "figure_caption")
