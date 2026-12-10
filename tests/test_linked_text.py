import unittest
from rmb.identifiers import SourceIdentifiers, encode_identifiers, restore_identifiers


class PrintedLinkTests(unittest.TestCase):
    def test_style_split_link_and_wrapped_extension(self):
        url = "https://example.org/data/run_summary_notes.html"
        source = ("<b1>Results: </b1><b3>https://example.org/data/run</b3>"
                  "<b5><b6>summary</b6><b8><b9>notes. html</b9><b11>. Continue.</b11>")
        ids = SourceIdentifiers(["Results: https://example.org/data/run_summary_notes.\nhtml. Continue."], [url])
        names = ids.bindings(source)
        self.assertEqual(list(names), [url])
        prompt = encode_identifiers(source, names)
        self.assertEqual(prompt, f"<b1>Results: </b1>⟦{url}⟧<b11>. Continue.</b11>")
        output = prompt.replace("Results: ", "结果：").replace(". Continue.", "。后续。")
        self.assertEqual(restore_identifiers(output, names),
                         source.replace("Results: ", "结果：").replace(". Continue.", "。后续。"))
        self.assertIsNone(restore_identifiers(output.replace("summary", "摘要"), names))

    def test_redirect_and_surrounding_prose(self):
        url = "https://example.org/a"
        ids = SourceIdentifiers(["Read " + url + " here."], ["https://hidden.example/redirect"])
        source = "<b2>Read " + url + " here.</b2>"
        self.assertEqual(encode_identifiers(source, ids.bindings(source)),
                         "<b2>Read ⟦" + url + "⟧ here.</b2>")
        self.assertFalse(ids.bindings("Use https://hidden.example/redirect"))
        self.assertFalse(ids.bindings("See https://example.org/another"))
