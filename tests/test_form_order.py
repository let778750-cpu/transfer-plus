"""Regression for paint order when text surrounds nested and reused Form XObjects."""
import tempfile
import unittest
from pathlib import Path

import pymupdf


class FormOrderTests(unittest.TestCase):
    def test_parsed_glyphs_follow_the_nested_content_streams(self):
        from babeldoc import _rust_il
        from babeldoc.rust_debug_service import RustDebugSerializerService

        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / "forms.pdf"
            with pymupdf.open() as outer, pymupdf.open() as middle, pymupdf.open() as inner:
                leaf = inner.new_page(width=120, height=40)
                leaf.insert_text((8, 20), "DEEP")

                child = middle.new_page(width=350, height=190)
                child.insert_text((8, 20), "CHILD-A")
                child.show_pdf_page(pymupdf.Rect(40, 30, 160, 70), inner, 0)
                child.insert_text((8, 110), "CHILD-B")

                page = outer.new_page(width=400, height=720)
                page.insert_text((12, 30), "BEFORE")
                page.show_pdf_page(pymupdf.Rect(50, 100, 350, 300), middle, 0)
                page.insert_text((12, 350), "BETWEEN")
                page.show_pdf_page(pymupdf.Rect(50, 400, 350, 600), middle, 0)
                page.insert_text((12, 660), "AFTER")
                outer.save(pdf)

            parsed = _rust_il.parse_prepared_pdf(str(pdf))
            document = RustDebugSerializerService().materialize_document(parsed.artifact())
            text = "".join(c["char_unicode"] for c in document["page"][0]["pdf_character"])
            nested = "CHILD-ADEEPCHILD-B"
            self.assertEqual(text, f"BEFORE{nested}BETWEEN{nested}AFTER")
