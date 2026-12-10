"""Exact, independently evidenced source text may pass unchanged in the PDF."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from rmb.babeldoc_translator import BATCH_INPUT, SINGLE_INPUT, make_translator, validate_output
from rmb.config import DEFAULTS
from rmb.identifiers import SourceIdentifiers
from test_babeldoc_flow import FakeEngine


class SourceLiteralTests(unittest.TestCase):
    pages = ["We compare SATzilla11 and other methods.\nimport sklearn\nLibrary function",
             "Scenario\nSATzilla11\nBNSL-2016"]

    def test_identifiers_require_an_exact_line_and_independent_witness(self):
        names = SourceIdentifiers(self.pages + [
            "The recorded value is SoftSpot23.\nSoftSpot23\n"
            "Table2\nSee Table2 for the results.\n"
            "NoWitness42\nNoWitness42\n"
            "ConfusedName77\nWe measured ConfusedName770 twice.\n"
            "BoundTag56\nWe recorded model-BoundTag56 during training.",
        ])
        for literal in ("import sklearn", "SATzilla11", "SoftSpot23"):
            self.assertEqual(names.bindings(literal), {literal: literal})
        for prose in ("Table2", "NoWitness42", "ConfusedName77", "BoundTag56", "SATzilla12",
                      "satzilla11", "<b1>SATzilla11</b1>", "AS-LLM<b1>as:",
                      "We compare SATzilla11 and other methods."):
            self.assertEqual(names.bindings(prose), {}, prose)

    def test_isolated_import_needs_context_and_no_conflicting_occurrence(self):
        names = SourceIdentifiers([
            "import prices\nfrom countries import goods\nImports continued to rise.\n"
            "import shadow\nCode snippet\n",
            "The trade statistic includes\nimport shadow\nand domestic trade.",
            "import mypackage as pkg\npkg.transform(data)\n"
            "from stats import rank\nrank(data)\n"
            "import tariffs; delete()\nLibrary function\n"
            "import alpha # keep this source comment\n",
            "Python code", "import on_next_page"
        ])
        for literal in ("import mypackage as pkg", "from stats import rank"):
            self.assertEqual(names.bindings(literal), {literal: literal})
        for prose in ("import prices", "from countries import goods", "import shadow",
                      "import tariffs; delete()", "import alpha # keep this source comment",
                      "import on_next_page", "import mypackage", "rank(data)"):
            self.assertFalse(names.bindings(prose), prose)

    def test_resource_and_wrapped_version_require_independent_source_usage(self):
        pages = ["We used the library DataLab. We ran Pulsar Jet 2.4, NovaLab X4 Mini and Comet 2 Fast Preview.",
                 "DataLab\nNovaLab:\nX4 Mini\nComet 2\nFast Preview\nPulsar\nJet 2.4\nTable\nY2 Small\nLostKit:\nZ9 Pro\nGroup 3\nControl Group"]
        names = SourceIdentifiers(iter(pages))
        for s in ("DataLab", "NovaLab:", "X4 Mini", "Comet 2", "Fast Preview", "Pulsar", "Jet 2.4"):
            self.assertEqual(names.bindings(s), {s: s})
        for s in ("Y2 Small", "Z9 Pro", "LostKit:", "NovaLab X4 Maxi", "Group 3", "Control Group"):
            self.assertFalse(names.bindings(s))

    def test_native_batch_single_and_cache_preserve_exact_literals(self):
        self.enterContext(FakeEngine(Path("unused")))
        client = self.enterContext(patch("openai.OpenAI")).return_value
        tr = make_translator(dict(DEFAULTS, qps=100000), "test", source_pages=self.pages)
        pool = {}
        tr.cache = Mock(get=pool.get, set=pool.__setitem__)
        literals = ["import sklearn", "SATzilla11"]

        def batch(sources):
            return BATCH_INPUT + json.dumps([{"id": i, "input": s} for i, s in enumerate(sources)])

        params = {"request_json_mode": True}
        for source in literals:
            prompt = SINGLE_INPUT + source
            pool[prompt] = "错误地改写"
            self.assertEqual(tr.llm_translate(prompt), source)
        rows = tr.llm_translate(batch(literals), rate_limit_params=params)
        self.assertEqual([r["output"] for r in json.loads(rows)], literals)

        mixed = batch(literals + ["Results for 12 cases"])
        wrong_literals = json.dumps([
            {"id": 0, "output": "导入sklearn"},
            {"id": 1, "output": "SATzilla12"},
            {"id": 2, "output": "12个案例的结果"},
        ])
        with patch.object(tr, "_request", return_value=wrong_literals) as request:
            live = tr.llm_translate(mixed, ignore_cache=True, rate_limit_params=params)
            self.assertEqual([r["output"] for r in json.loads(live)], literals + ["12个案例的结果"])
            request.assert_called_once()
        pool[mixed] = wrong_literals
        rows = tr.llm_translate(mixed, rate_limit_params=params)
        self.assertEqual([r["output"] for r in json.loads(rows)], literals + ["12个案例的结果"])
        client.chat.completions.create.assert_not_called()
        self.assertFalse(tr.kept_original)
        self.assertEqual(validate_output("AS-LLM<b1>as:", "AS-LLM<b1>as:"), "not_translated")
        self.assertEqual(validate_output("Delay was 12 ms.", "延迟为13毫秒。"), "quantity_changed")


if __name__ == "__main__":
    unittest.main()
