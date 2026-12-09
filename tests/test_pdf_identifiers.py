import json
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from rmb.identifiers import SourceIdentifiers, encode_identifiers, restore_identifiers
from rmb.babeldoc_translator import checked_batch


class SourceIdentifierTests(unittest.TestCase):
    def setUp(self):
        self.ids = SourceIdentifiers(["We report the val_score after training. Use SNAKE_CASE format."])

    def test_rebinds_source_spelling_without_requiring_same_word_order(self):
        s = "Use SNAKE<b12>CASE format."
        names = self.ids.bindings(s)
        self.assertEqual(encode_identifiers(s, names), "Use ⟦SNAKE_CASE⟧ format.")
        for accepted in ("名称的格式为⟦SNAKE_CASE⟧。", "名称的格式为SNAKE_CASE。"):
            self.assertEqual(restore_identifiers(accepted, names), "名称的格式为SNAKE<b12>CASE。")
        for wrong in ("格式为全大写。", "SNAKE_CASE 与 ⟦SNAKE_CASE⟧", "格式为SNAKE_CASE_OLD"):
            self.assertIsNone(restore_identifiers(wrong, names))

    def test_requires_matching_source_text_and_context(self):
        for wrong in ("The ratio SNAKE<b12>CASE here.", "Use SNAKE<b12>BODY format.",
                      "Use SNAKE<b12>CASE format.</b12>", "Use SNAKE<b12>CASE format. Then <b12>.",
                      "Use SNAKE<b12>CASE format. Use SNAKE<b3>CASE format."):
            self.assertFalse(self.ids.bindings(wrong))
        self.assertEqual(self.ids.bindings("val<b9>score"), {"val_score": "val<b9>score"})
        self.assertEqual(self.ids.bindings("val_score"), {"val_score": "val_score"})

    def test_mixed_batch_restores_each_opaque_id_and_skips_a_pure_label(self):
        inputs = ["Use SNAKE<b12>CASE format.", "val<b9>score", "Compute the ratio."]
        names = [self.ids.bindings(s) for s in inputs]
        raw = json.dumps([{"id": 0, "output": "使用全大写格式。"}, {"id": 2, "output": "计算比率。"}])
        body, missing = checked_batch(inputs, raw, names)
        self.assertEqual(missing, 1)
        self.assertEqual([r["output"] for r in json.loads(body)], [None, inputs[1], "计算比率。"])
