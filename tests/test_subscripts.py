"""Scientific identifiers with geometrically confirmed subscripts."""
import sys
import unittest
from pathlib import Path

import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from rmb.identifiers import SourceIdentifiers, encode_identifiers, restore_identifiers
from rmb.subscripts import printed_subscripts, unique_subscripts


class SubscriptTests(unittest.TestCase):
    def identifier(self, drop=1.5, repeat=False, gap=0):
        with fitz.open() as doc:
            page = doc.new_page()
            text = "the model space of NET"
            x = 60 + fitz.get_text_length(text, fontsize=10)
            page.insert_text((60, 120), text, fontsize=10)
            page.insert_text((x + gap, 120 + drop), "k", fontsize=7)
            page.insert_text((x + gap + fitz.get_text_length("k", fontsize=7), 120), ", see below.", fontsize=10)
            if repeat:
                page.insert_text((60, 145), text + " is unchanged.", fontsize=10)
            tp = page.get_textpage(flags=fitz.TEXTFLAGS_TEXT)
            pages = [page.get_text(textpage=tp)]
            return SourceIdentifiers(pages, subscripts=unique_subscripts(pages, printed_subscripts(tp)))

    def test_native_subscript_stays_with_identifier_through_translation_and_cache(self):
        ids = self.identifier()
        source = "<b1>is the model space of NET<b2>, see below."
        bindings = ids.bindings(source)
        self.assertEqual(bindings, {"NET_k": "NET<b2>"})
        self.assertIn("⟦NET_k⟧", encode_identifiers(source, bindings))
        for output in ("⟦NET_k⟧的模型空间为<b1>。", "NET的模型空间<b2>为<b1>。"):
            self.assertEqual(restore_identifiers(output, bindings), "NET<b2>的模型空间为<b1>。")
        self.assertIsNone(restore_identifiers("NET与另一个NET的空间<b2>。", bindings))
        self.assertIsNone(restore_identifiers("NET的模型、<b2>及其他。", bindings))

    def test_geometry_and_unique_context_are_required(self):
        source = "the model space of NET<b2>, see below."
        for ids in (self.identifier(drop=-2), self.identifier(drop=0),
                    self.identifier(gap=4), self.identifier(repeat=True)):
            self.assertFalse(ids.bindings(source))
        ids = self.identifier()
        self.assertFalse(ids.bindings("Another usage of NET<b2>, see below."))
        self.assertFalse(ids.bindings("the model space of NET<b2>, see </b2>below."))
        self.assertFalse(ids.bindings("the model space of NET<b2> in the example."))
