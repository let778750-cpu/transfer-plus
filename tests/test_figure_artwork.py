import sys
import unittest
from pathlib import Path
import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from rmb.figure_artwork import _white_underlay, audit_figure_page, recover_figure_artwork


class OriginalArtworkTests(unittest.TestCase):
    def test_fractional_underlay_expands_only_into_verified_white_margin(self):
        with fitz.open() as src, fitz.open() as out:
            source, target = src.new_page(), out.new_page()
            box = fitz.Rect(60.6, 90.5, 130.4, 180.1)
            backing = _white_underlay(box, source, target, 1.5)
            self.assertTrue(backing.contains(box))
            self.assertGreater(backing.width, box.width)
            for page in (target, source):
                page.draw_line((60.15, 105), (60.15, 145), width=.18)
                self.assertEqual(_white_underlay(box, source, target, 1.5), box)

    def test_reopen_original_vector_fidelity_and_neighbouring_links(self):
        with fitz.open() as src, fitz.open() as out:
            box = fitz.Rect(40, 60, 260, 210)
            for doc, font, caption in ((src, "tiit", "Figure 3: Flow"), (out, "tiro", "Translated caption")):
                page = doc.new_page(width=330, height=420)
                page.draw_rect((70, 90, 170, 160), color=(.2,.5,.7))
                page.insert_text((95, 130), "Index", fontname=font, fontsize=17)
                page.insert_text((40, 240), caption)
            out[0].insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(38,226,175,242), "uri":"https://example.org/caption"})
            out[0].add_text_annot((45,270), "reader")
            self.assertTrue(audit_figure_page(src[0], out[0], [box]))
            self.assertEqual(recover_figure_artwork(src, out, {0: [box]}, lambda: None), 1)
            with fitz.open(stream=out.tobytes(), filetype="pdf") as saved:
                self.assertFalse(audit_figure_page(src[0], saved[0], [box]))
                self.assertEqual(saved[0].get_text().count("Index"), 1)
                self.assertIn("Translated caption", saved[0].get_text())
                self.assertEqual(saved[0].get_links()[0]["uri"], "https://example.org/caption")
                self.assertEqual(next(saved[0].annots()).info["content"], "reader")
                self.assertEqual(recover_figure_artwork(src, saved, {0:[box]}, lambda: None), 0)

    def test_localized_panel_caption_ink_over_blank_margin(self):
        with fitz.open() as src, fitz.open() as out:
            for doc, size in ((src, 8), (out, 13)):
                page = doc.new_page(width=300,height=390)
                page.draw_rect((30,55,230,115),color=(.2,.4,.6))
                page.insert_text((55,150), "(b) Outcome", fontsize=size)
            box = fitz.Rect(20,35,250,140)
            self.assertFalse(audit_figure_page(src[0], out[0], [box], [(50,137,170,155)]))
            src[0].draw_line((57,132),(117,132),width=3)
            self.assertTrue(audit_figure_page(src[0], out[0], [box], [(50,137,170,155)]))

    def test_new_text_in_artwork_is_not_covered(self):
        with fitz.open() as src, fitz.open() as out:
            for doc in (src, out):
                doc.new_page().draw_rect((20,20,140,170), color=(.3,.2,.6))
            out[0].insert_text((50,70), "Body continued here")
            box = fitz.Rect(18,18,142,175)
            self.assertEqual(recover_figure_artwork(src, out, {0:[box]}, lambda: None), 0)
            self.assertTrue(audit_figure_page(src[0], out[0], [box]))
            self.assertIn("Body continued here", out[0].get_text())
