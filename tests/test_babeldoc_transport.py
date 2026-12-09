import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from rmb.babeldoc_translator import BATCH_INPUT, SINGLE_INPUT, make_translator, validate_output
from rmb.config import DEFAULTS, config_fingerprint
from test_babeldoc_flow import FakeEngine


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(FakeEngine(Path("unused")))
        self.client = self.enterContext(patch("openai.OpenAI")).return_value
        self.tr = make_translator(dict(DEFAULTS, qps=100000), "test")
        self.cache = {}
        self.tr.cache = Mock(get=self.cache.get, set=self.cache.__setitem__)
        self.prompt = "You are a professional translator" + BATCH_INPUT + json.dumps([
            {"id": 0, "input": "Value <b1>"},
            {"id": 1, "input": "See <b2>"},
        ])
        self.params = {"request_json_mode": True}

    def test_decimal_across_three_styled_spans_keeps_its_separator(self):
        from rmb.babeldoc_translator import checked_batch, restore_styled_decimal
        value = "<b9>0</b9><b11>.</b11><b13>01</b13>"
        source = "L2 weight decay of " + value
        damaged = "L2权重衰减为" + value.replace(">.<", ">。<")
        body, missing = checked_batch([source], json.dumps([{"id": 0, "output": damaged}]))
        self.assertEqual(missing, 0)
        self.assertEqual(json.loads(body)[0]["output"], "L2权重衰减为" + value)
        changed = damaged.replace(">01<", ">10<")
        self.assertEqual(restore_styled_decimal(source, changed), changed)
        self.assertEqual(restore_styled_decimal("A sentence.", "一句话。"), "一句话。")

    def responses(self, *texts):
        self.client.chat.completions.create.side_effect = [
            Mock(choices=[Mock(finish_reason="stop", message=Mock(content=text))], usage=None)
            for text in texts
        ]

    def test_success_and_probe(self):
        raw = '[{"id":1,"output":"见 <b2>"},{"id":0,"output":"值 <b1>"}]'
        self.responses(raw)
        self.assertIsNone(self.tr.do_llm_translate(None))
        result = self.tr.llm_translate(self.prompt, rate_limit_params=self.params)
        self.assertEqual([x["id"] for x in json.loads(result)], [0, 1])
        self.assertEqual(self.tr.llm_translate(self.prompt, rate_limit_params=self.params), result)
        self.assertEqual(self.tr.metrics["requests"], 1)
        self.assertEqual(self.tr.translate_cache_call_count, 1)

    def test_scoped_invalid_ids_and_tags(self):
        for raw, missing in [
            ('[{"id":0,"output":"值 <b1>"},{"id":1,"output":"见 <b1>"}]', [1]),
            ('[{"id":0,"output":"值 <b1>"},{"id":0,"output":"值 <b1>"}]', [0, 1]),
            ('[{"id":true,"output":"值 <b1>"}]', [0, 1]),
            (self.prompt, [0, 1]),
        ]:
            self.cache.clear()
            self.responses(raw)
            result = json.loads(self.tr.llm_translate(self.prompt, rate_limit_params=self.params))
            self.assertEqual([r["id"] for r in result if r["output"] is None], missing)
            self.assertNotIn(self.prompt, self.cache)

    def test_resume_reuses_only_verified_members_of_a_partial_batch(self):
        self.responses('[{"id":0,"output":"值 <b1>"},{"id":1,"output":"丢失标记"}]')
        first = self.tr.llm_translate(self.prompt, rate_limit_params=self.params)
        self.assertNotIn(self.prompt, self.cache)
        self.assertEqual(json.loads(next(iter(self.cache.values()))), [{"id": 0, "output": "值 <b1>"}])
        self.assertEqual(self.tr.llm_translate(self.prompt, rate_limit_params=self.params), first)
        self.assertEqual(self.tr.metrics["requests"], 1)

    def test_corrective_single_never_caches_prompt_or_failed_source(self):
        prompt = "You are a professional translator" + SINGLE_INPUT + "Value <b1>"
        self.responses(prompt, "译文缺少标记")
        self.assertEqual(self.tr.llm_translate(prompt), "Value <b1>")
        self.assertEqual(len(self.tr.kept_original), 1)
        self.assertNotIn(prompt, self.cache)
        self.responses("值 <b1>")
        self.assertEqual(self.tr.llm_translate(prompt), "值 <b1>")
        self.assertEqual(self.tr.metrics["correctiveRequests"], 1)

    def test_quota_stops_retries_and_cache_writes(self):
        from rmb.translator import ModelQuotaExceeded
        error = RuntimeError()
        error.body = {"error": {"code": "1308"}}
        self.client.chat.completions.create.side_effect = error
        for _ in range(2):
            with self.assertRaises(ModelQuotaExceeded):
                self.tr.llm_translate(self.prompt, rate_limit_params=self.params)
        self.assertEqual(self.tr.metrics["requests"], 1)
        self.assertFalse(self.cache)

    def test_scientific_values_and_units(self):
        source = "At −3.5 °C, the delay was 0.005 s and the error was 12.0 percent."
        self.assertIsNone(validate_output(source, "在 −3.5 摄氏度，延迟为 5 毫秒，误差为百分之12。"))
        for translation in ("在 3.5 摄氏度，延迟为 5 ms，误差为 12%。",
                            "在 −3.5 摄氏度，延迟为 5 s，误差为 12%。",
                            "在 −3.5 摄氏度，延迟为 5 毫秒，误差为 21%。"):
            self.assertEqual(validate_output(source, translation), "quantity_changed")
        self.assertIsNone(validate_output("Measured at 1,000 Hz.", "测量频率为 1 kHz。"))
        self.assertIsNone(validate_output("The error was 5%-10%.", "误差为 5% 至 10%。"))
        self.assertIsNone(validate_output("The delay is at least .5 s.", "延迟不低于500毫秒。"))
        self.assertEqual(validate_output("The delay is at least .5 s.", "延迟至多500毫秒。"), "quantity_changed")
        self.assertEqual(validate_output("The time is no more than 20 ms.", "时间超过20毫秒。"), "quantity_changed")
        self.assertIsNone(validate_output("An increase of 5 percentage points.", "增加了5个百分点。"))
        self.assertEqual(validate_output("An increase of 5 percentage points.", "增加了5%。"), "quantity_changed")
        source = "to 80.5% (7.7% point absolute improvement), and to 86.7% (4.6% absolute improvement)"
        self.assertIsNone(validate_output(source, "提高至80.5%（绝对提升7.7个百分点），并达到86.7%（绝对提升4.6%）"))

    def test_complete_fenced_batch_is_normalized_before_caching(self):
        self.responses('```json\n[{"id":0,"output":"值 <b1>"},{"id":1,"output":"见 <b2>"}]\n```')
        result = self.tr.llm_translate(self.prompt, rate_limit_params=self.params)
        self.assertEqual(json.loads(self.cache[self.prompt]), json.loads(result))

    def test_verbatim_identifiers_are_valid_but_ordinary_prose_still_needs_translation(self):
        for text in ("OpenAI GPT", "GloVe", "##ing", "ESIM<b1>GloVe"):
            self.assertIsNone(validate_output(text, text))
        link = "<b1>https://example.org/data- archive.html"
        self.assertIsNone(validate_output(link, link.replace("data- ", "data-")))
        self.assertEqual(validate_output(link, "<b1>相关网址"), "identifier_changed")
        self.assertEqual(validate_output("##ing", "##in"), "identifier_changed")
        for text in ("Results and Discussion", "The OpenAI model", "Research Results"):
            self.assertEqual(validate_output(text, text), "not_translated")

    def test_protected_integer_part_and_published_metric_survive(self):
        from rmb.quantities import changed_scores
        source = "<b23><b24>.1F1 improvement over the previous best system.</b24>"
        correct = "<b23><b24>.1 F1 的提升。</b24>"
        self.assertIsNone(validate_output(source, correct))
        self.assertEqual(validate_output(source, correct.replace(".1", "1.1")), "quantity_changed")
        source_page = "We observe a +5.1 F1 improvement over the previous best system."
        self.assertTrue(changed_scores(source_page, "较早先改善 +51.1\x03F1。"))
        self.assertFalse(changed_scores(source_page, "较早先改善 +5.10F1。"))
        self.assertTrue(changed_scores(source_page, "较早先改善 +51.\n1 F1。"))

    def test_long_retry_after_and_authentication_stop_all_waiters(self):
        from rmb.babeldoc_translator import ProviderUnavailable
        for status in (401, 429):
            tr = make_translator(DEFAULTS, "test")
            error = RuntimeError()
            error.status_code = status
            error.response = Mock(headers={"retry-after": "900"})
            self.client.chat.completions.create.side_effect = error
            for _ in range(2):
                with self.assertRaises(ProviderUnavailable):
                    tr.do_llm_translate(self.prompt, rate_limit_params=self.params)
            self.assertEqual(tr.metrics["requests"], 1)

    def test_cache_identity_tracks_content_only(self):
        self.assertEqual(config_fingerprint(DEFAULTS), config_fingerprint(dict(DEFAULTS, qps=1)))
        for key in ("model", "baseUrl", "glossary"):
            self.assertNotEqual(config_fingerprint(DEFAULTS), config_fingerprint(dict(DEFAULTS, **{key: "other"})))
