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

    def test_total_cost_is_not_an_increment_or_frequency(self):
        for source in ("Both passes are twice as expensive as a single pass.",
                       "Both passes cost twice as much as a single pass.",
                       "Both incur two times the cost of a single pass."):
            self.assertIsNone(validate_output(source, "两次处理的成本是单次处理的两倍。"))
            for bad in ("两次处理比单次处理昂贵两倍。", "成本比单次处理高了两倍。",
                        "内存是两倍；成本更高。", "成本是单次处理的12倍。"):
                self.assertEqual(validate_output(source, bad), "cost_ratio_changed")
        self.assertIsNone(validate_output("We measured the cost twice.", "我们测量了两次成本。"))
        self.assertIsNone(validate_output("Cost increased by 200%.", "成本增加了200%。"))

    def test_cost_multiplier_keeps_scope_and_bounds(self):
        self.assertEqual(validate_output("A is twice as costly as B.",
                         "成本不变，吞吐量是乙的两倍。"), "cost_ratio_changed")
        for modifier, good, wrong in (
            ("approximately", "甲的成本约为乙的两倍。", "甲的成本是乙的两倍。"),
            ("at most", "甲的成本最多是乙的两倍。", "甲的成本至少是乙的两倍。"),
            ("less than", "甲的成本不到乙的两倍。", "甲的成本超过乙的两倍。"),
            ("not", "甲的成本并非乙的两倍。", "甲的成本是乙的两倍。"),
        ):
            source = f"A is {modifier} twice as expensive as B."
            self.assertIsNone(validate_output(source, good))
            self.assertEqual(validate_output(source, wrong), "cost_ratio_changed")

    def test_incumbent_depends_on_the_source_context(self):
        from rmb.babeldoc_translator import checked_batch
        source = "The solver found a new incumbent on trial 14."
        good = "求解器在第14次试验找到了新的最优可行解。"
        bad = "求解器在第14次试验找到了一位新的现任者。"
        self.assertIsNone(validate_output(source, good))
        self.assertEqual(validate_output(source, bad), "optimization_term_changed")
        self.assertEqual(validate_output("Incumbent traces", "现任者轨迹"), "optimization_term_changed")
        self.assertIsNone(validate_output("The incumbent mayor won the election.", "现任市长赢得选举。"))
        response = json.dumps([{"id": 0, "output": bad}, {"id": 1, "output": "现任市长赢得选举。"}])
        checked, missing = checked_batch([source, "The incumbent mayor won the election."], response)
        self.assertEqual(missing, 1)
        self.assertIsNone(json.loads(checked)[0]["output"])

    def test_literal_only_rows_preserve_signed_numbers_and_identifiers(self):
        from rmb.babeldoc_translator import checked_batch, literal_only
        literals = ["<b1>−3.25%</b1>", "https://example.org/weights", "10.1234/Table.5", "##ing",
                    "Solver.Update(<b1>x</b1>)", "x := obj.next(x, 12)"]
        self.assertFalse(literal_only("Run solver.next(x) first."))
        self.assertEqual(validate_output("Solver.Update(x)", "Solver.Update(y)"), "identifier_changed")
        prompt = BATCH_INPUT + json.dumps([{"id": i, "input": s} for i, s in enumerate(literals)])
        result = self.tr.llm_translate(prompt, rate_limit_params=self.params)
        self.assertEqual([row["output"] for row in json.loads(result)], literals)
        self.assertEqual(self.tr.llm_translate(SINGLE_INPUT + literals[2]), literals[2])
        self.client.chat.completions.create.assert_not_called()
        mixed, missing = checked_batch([literals[0], "The score decreased."],
                                      json.dumps([{"id": 0, "output": "3.25%"}]))
        self.assertEqual(json.loads(mixed)[0]["output"], literals[0])
        self.assertEqual(missing, 1)
        self.assertFalse(literal_only("At least 3.25%"))
        self.assertFalse(literal_only("See https://example.org/weights"))
        for code in ("X17-fc", "Q2.<b1>m<b2>cf"):
            self.assertIsNone(validate_output(code, code))
            self.assertFalse(literal_only(code))
        self.assertEqual(validate_output("cost-based", "cost-based"), "not_translated")

    def test_ambiguous_cost_in_batch_and_cache_requires_anew_translation(self):
        source = "This is twice as expensive as a single bidirectional model."
        prompt = "Context" + BATCH_INPUT + json.dumps([{"id": 0, "input": source}])
        bad = json.dumps([{"id": 0, "output": "这比单个双向模型昂贵两倍。"}])
        self.cache[prompt] = bad
        self.responses(bad)
        self.assertIsNone(json.loads(self.tr.llm_translate(prompt, rate_limit_params=self.params))[0]["output"])
        fallback = "Context" + SINGLE_INPUT + source
        good = "其成本是单个双向模型的两倍。"
        self.responses("成本比单个双向模型高两倍。", good)
        self.assertEqual(self.tr.llm_translate(fallback), good)
        self.assertEqual(self.cache[fallback], good)
        system = self.client.chat.completions.create.call_args.kwargs["messages"][0]["content"]
        self.assertIn("总成本", system)

    def test_protected_formula_moves_with_its_variable_after_tag_loss(self):
        source = "The error for n <b1> observations is below <b2> when the controlled experiment includes 20 trials."
        prompt = SINGLE_INPUT + source
        self.responses("标记缺失", "仍然缺失", "在20次试验中，⟦R1⟧个观测值的误差低于⟦R2⟧。")
        self.assertEqual(self.tr.llm_translate(prompt), "在20次试验中，n <b1>个观测值的误差低于<b2>。")
        self.assertEqual(self.tr.metrics["structuredRecoveryRequests"], 1)
        self.assertEqual(self.tr.metrics["structuredRecoveries"], 1)
        self.assertFalse(self.tr.kept_original)

    def test_damaged_recovery_cannot_enter_the_cache(self):
        source = "The error for n <b1> observations is below <b2> when the controlled experiment includes 20 trials."
        prompt = SINGLE_INPUT + source
        for invalid in ("在20次试验中，⟦R1⟧低于⟦R1⟧", "在21次试验中，⟦R1⟧低于⟦R2⟧",
                        "在20次试验中，⟦R1⟧低于k⟦R2⟧"):
            self.responses("受损", "受损", invalid)
            self.assertEqual(self.tr.llm_translate(prompt), source)
            self.assertNotIn(prompt, self.cache)
        self.assertEqual(self.tr.metrics["structuredRecoveries"], 0)

    def test_styled_recovery_checks_each_fragment_before_joining(self):
        from rmb.tagged_recovery import recover_tagged_prose
        src = "We processed 4 complete trials <b1>before the second stage</b1> and evaluated 9 more configurations."
        good = [{"id": 0, "output": "我们处理了4次完整试验"}, {"id": 2, "output": "在第二阶段之前"},
                {"id": 4, "output": "并评估了另外9种配置。"}]
        self.assertIn("<b1>在第二阶段之前</b1>", recover_tagged_prose(src, lambda _: json.dumps(good)))
        for bad in (good[:-1], [good[0], good[0], good[2]],
                    [dict(good[0], output="我们处理了9次完整试验"), good[1], dict(good[2], output="评估了4种配置")]):
            self.assertIsNone(recover_tagged_prose(src, lambda _: json.dumps(bad)))
        for short in ("Value <b1>", "<code>Summary of the following set of fifteen scientific results in this study</code>"):
            self.assertIsNone(recover_tagged_prose(short, lambda _: self.fail("unnecessary request")))

    def test_highlighted_term_can_move_in_text_while_keeping_its_definition(self):
        src = "<b1><b2>Range</b2>: the distance from the smallest observed value to the largest value in this sample."
        self.responses("标签损坏", "标记遗漏", "极差：这个样本中最大观测值与最小观测值的距离。")
        got = self.tr.llm_translate(SINGLE_INPUT + src)
        self.assertEqual(got, "<b1><b2>极差</b2>：这个样本中最大观测值与最小观测值的距离。")

    def test_definition_with_invented_value_retries_using_scoped_fragments(self):
        src = "<b1><b2>Range</b2>: the distance from the smallest observed value to the largest value in this sample."
        fixes = [{"id": 4, "output": "极差"}, {"id": 6, "output": "：这个样本中最大值与最小值的距离。"}]
        self.responses("损坏", "损坏", "极差：样本中数值为 17。", "```json\n" + json.dumps(fixes) + "\n```")
        self.assertEqual(self.tr.llm_translate(SINGLE_INPUT + src), "<b1><b2>极差</b2>：这个样本中最大值与最小值的距离。")

    def test_identifier_encoding_preserves_native_batch_context(self):
        tr = make_translator(dict(DEFAULTS, qps=100000), "test", source_pages=["Use UPPER_CASE format."])
        items = [{"id": 0, "input": "Use UPPER<b1>CASE format.", "layout_label": "table_caption"}]
        prompt = BATCH_INPUT + json.dumps(items)
        self.responses(json.dumps([{"id": 0, "output": "采用⟦UPPER_CASE⟧格式。"}]))
        value = tr.do_llm_translate(prompt, rate_limit_params=self.params)
        self.assertEqual(json.loads(value)[0]["output"], "采用UPPER<b1>CASE格式。")
        sent = self.client.chat.completions.create.call_args.kwargs["messages"][-1]["content"]
        self.assertEqual(json.loads(sent.split(BATCH_INPUT)[-1])[0]["layout_label"], "table_caption")

    def test_metric_comparison_keeps_margin_distinct_from_absolute_score(self):
        src = "A outperforms B by <b1>7</b1><b3>.</b3><b5>5%</b5> F1 on one task and by<b7>3%</b7> on the other."
        num = "<b1>7</b1><b3>.</b3><b5>5%</b5>"
        self.assertIsNone(validate_output(src, f"第一项任务中甲的 F1 比乙高{num}，另一项任务高出<b7>3%</b7>。"))
        self.assertIsNone(validate_output(src, f"两项任务中，甲比乙分别高出{num}和<b7>3%</b7>。"))
        for bad in (f"甲以{num}的F1分数优于乙，另一项任务高出<b7>3%</b7>。",
                    f"甲在第一项任务的F1高达{num}，另一项任务高出<b7>3%</b7>。"):
            self.assertEqual(validate_output(src, bad), "comparison_margin_changed")
        self.assertIsNone(validate_output("A achieved 7.5% F1.", "甲取得了7.5%的F1分数。"))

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
