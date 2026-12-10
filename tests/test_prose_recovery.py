"""Regression checks for scientific word wrapping and protected variables."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from rmb.tagged_recovery import _confirmed_line_wraps, recover_tagged_prose, cross_page_unit


class VerifiedWordWrapTests(unittest.TestCase):
    def test_only_source_verified_line_breaks_are_joined(self):
        source = "experimental result- s. Next consider a distance- x."
        pages = ["We compare experimental result-\ns. This gives exact results. Distances vary."]
        self.assertEqual(_confirmed_line_wraps(source, pages), "experimental results. Next consider a distance- x.")
        self.assertEqual(_confirmed_line_wraps(source, ["result- s. Results."]), source)
        self.assertEqual(_confirmed_line_wraps(source, ["result-\ns."]), source)

    def test_split_unit_is_located_only_from_an_unambiguous_next_page(self):
        source = "The absolute difference reached more than 12 percentage</b2>"
        first = "Journal\n19\n" + source.partition("<")[0]
        second = "Journal\n20\npoints above the previous result."
        issue = cross_page_unit(source, [first, second])
        self.assertEqual((issue["page"], issue["endPage"]), (1, 2))
        self.assertIsNone(cross_page_unit(source, [first, "Other body text.\n" + second]))
        self.assertIsNone(cross_page_unit(source, [first, second, first, second]))
        self.assertIsNone(cross_page_unit(source, [first, "percent above the previous result."]))

    def test_true_variable_remains_mandatory_after_confirmed_word_repair(self):
        source = "<b1>Data:</b1> We compare these experimental result- s and count the distinct data values for variable x in each group."
        pages = ["Compare experimental result-\ns and the stored results."]
        def call(value):
            return lambda _: json.dumps([{"id": 2, "output": "数据："}, {"id": 4, "output": value}])
        good = recover_tagged_prose(source, call("我们比较这些实验结果，并统计各组中变量 x 所取的不同值。"), pages)
        self.assertIn("实验结果", good)
        self.assertIsNone(recover_tagged_prose(source, call("我们比较这些实验结果并统计每组有多少不同值。"), pages))


if __name__ == "__main__":
    unittest.main()
