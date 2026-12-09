import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from rmb.pdf_write_workers import subset_fonts, save_clean


class WriterTests(unittest.TestCase):
    def test_font_and_clean_workers_preserve_text_paths_links_and_pixels(self):
        import pymupdf

        with tempfile.TemporaryDirectory() as directory:
            source, subset, clean = [Path(directory) / (name + ".pdf") for name in ("source", "subset", "clean")]
            with pymupdf.open() as document:
                page = document.new_page()
                page.insert_text((40, 70), "Original = 1.25")
                page.draw_line((39, 73), (113, 73))
                page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(40, 54, 112, 72),
                                  "uri": "https://example.org/paper"})
                document.set_toc([[1, "Results", 1]])
                document.save(source)
            subset_fonts(source, subset)
            save_clean(subset, clean)
            with pymupdf.open(source) as before, pymupdf.open(clean) as after:
                self.assertEqual(before[0].get_text(), after[0].get_text())
                self.assertEqual(before[0].get_pixmap().samples, after[0].get_pixmap().samples)
                self.assertEqual(before.get_toc(), after.get_toc())
                self.assertEqual(before[0].get_links()[0]["uri"], after[0].get_links()[0]["uri"])
                self.assertEqual(before[0].get_drawings()[0]["rect"], after[0].get_drawings()[0]["rect"])

    def test_failed_input_raises_in_child(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "incomplete.pdf"
            for func in (subset_fonts, save_clean):
                with self.assertRaises(Exception):
                    func(Path(directory) / "missing.pdf", output)
                self.assertFalse(output.exists())
