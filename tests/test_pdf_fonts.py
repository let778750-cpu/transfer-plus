import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from rmb.pdf_math import prepare_math


class LegacySymbolTests(unittest.TestCase):
    def make_source(self, root, custom_encoding=False):
        source = root / "source.pdf"
        with pymupdf.open() as doc:
            page = doc.new_page()
            ref = page.insert_font(fontname="symb")
            page.insert_text((40, 50), "a", fontname="symb")
            doc.xref_set_key(ref, "Encoding", "/WinAnsiEncoding" if custom_encoding else "null")
            doc.save(source)
        return source, ref

    def test_standard_symbol_gets_a_readable_map_on_an_engine_copy(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, ref = self.make_source(root)
            original_hash = hashlib.sha256(source.read_bytes()).digest()
            with pymupdf.open(source) as doc:
                original_pixels = doc[0].get_pixmap().samples
            prepared, regions = prepare_math(source, root / "input.pdf")
            self.assertEqual(regions, {})
            self.assertNotEqual(prepared, source)
            self.assertEqual(hashlib.sha256(source.read_bytes()).digest(), original_hash)
            with pymupdf.open(prepared) as doc:
                self.assertEqual(doc.xref_get_key(ref, "ToUnicode")[0], "xref")
                self.assertEqual(original_pixels, doc[0].get_pixmap().samples)
                self.assertEqual(prepare_math(prepared, root / "copy.pdf"), (prepared, {}))

    def test_explicit_encoding_is_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, _ = self.make_source(root, custom_encoding=True)
            self.assertEqual(prepare_math(source, root / "input.pdf"), (source, {}))
            self.assertEqual(list(root.iterdir()), [source])
