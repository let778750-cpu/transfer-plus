import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from rmb.babeldoc_translator import BATCH_INPUT, SINGLE_INPUT, checked_batch, make_translator, validate_output
from rmb.captions import audit_caption_page, caption_head
from rmb.config import DEFAULTS
from test_babeldoc_flow import FakeEngine


class CaptionTests(unittest.TestCase):
    def test_figure_identifier_and_chinese_body_are_separate(self):
        source = "<b1>Supplementary Fig. S3b</b1>: Accuracy across groups."
        self.assertIsNone(validate_output(source, "<b1>补充图 S3b</b1>：各组的准确率。"))
        for bad in ("<b1>图 S3b</b1>：各组的准确率。", "<b1>补充图 S3c</b1>：各组的准确率。"):
            self.assertEqual(validate_output(source, bad), "caption_number_changed")
        self.assertEqual(validate_output(source, "<b1>补充图 S3b</b1>：Accuracy across groups."),
                         "caption_text_missing")
        self.assertEqual(validate_output("Fig. 1: Results.", "图1：Results."), "caption_text_missing")
        self.assertIsNone(validate_output("Fig. 1: SciMap.", "图1：SciMap。"))
        self.assertFalse(caption_head("Figure 2.3 shows the spatial distribution."))
        self.assertFalse(caption_head("As reported in Figure 2: four samples failed."))
        self.assertTrue(caption_head("Figure A.3. Representative samples."))

    def test_panel_identity_survives_reordering_and_equivalent_units(self):
        src = "Figure 7: (a) Red bars: 2 ms. (b) Blue bars: 3 s."
        good = "图7：先看（b）蓝柱，3秒；再看（a）红柱，0.002秒。"
        self.assertIsNone(validate_output(src, good))
        for bad in ("图7：（a）红柱3秒；（b）蓝柱2毫秒。",
                    "图7：（a）蓝柱2毫秒；（b）红柱3秒。",
                    "图7：（a）红柱2毫秒；（a）蓝柱3秒。"):
            self.assertEqual(validate_output(src, bad), "caption_panel_changed")
        self.assertIsNone(validate_output("Fig. 6: (a–c) Dataset maps; (d) Overall result.",
                                          "图6：(a)至(c)为数据集地图；(d)为总体结果。"))

    def test_mixed_batch_and_single_retry_the_offending_caption(self):
        normal = "Figure 2 shows the accuracy of the procedure."
        cap = "Fig. 2 | Sample means. a, Accuracy on CPU. b, Accuracy on GPU."
        wrong = "图2：样本均值。a，GPU上的准确率。b，CPU上的准确率。"
        good = "图2：样本均值。a，CPU上的准确率。b，GPU上的准确率。"
        self.assertIsNone(validate_output(normal, "准确率见图2。"))
        response, failed = checked_batch([normal, cap], json.dumps(
            [{"id": 1, "output": wrong}, {"id": 0, "output": "准确率见图2。"}]))
        self.assertEqual(failed, 1)
        self.assertEqual([r["output"] for r in json.loads(response)], ["准确率见图2。", None])
        with FakeEngine(Path("unused")), patch("openai.OpenAI"):
            translator = make_translator(dict(DEFAULTS, qps=100000), "test")
            translator._request = Mock(side_effect=[wrong, good])
            result = translator.do_llm_translate(SINGLE_INPUT + cap)
            self.assertEqual(result, good)
            self.assertEqual(translator._request.call_count, 2)
            self.assertEqual(translator._request.call_args.args[0], SINGLE_INPUT + cap)

    def test_parallel_named_attributions_use_their_own_source(self):
        prefix = "Fig. 3: Local solvers. "
        sentence = "AX1, AX2, BX are adapted from code provided in <b1>,<b2>and <b3>from code provided in <b4>."
        src = prefix + sentence
        confused = "图3：本地求解器。AX1、AX2、BX改编自<b1>、<b2>和<b3>中提供的代码，<b4>中提供的代码。"
        parsed, missing = checked_batch([src], json.dumps([{"id": 0, "output": confused}]))
        self.assertEqual(missing, 0)
        self.assertEqual(json.loads(parsed)[0]["output"], "图3：本地求解器。AX1、AX2、BX改编自<b1>提供的代码，"
                         "<b2>、<b3>改编自<b4>提供的代码。")
        self.assertEqual(validate_output(src, confused), "caption_citation_changed")
        ordinary = "The data are adapted from code provided in [1], but some come from elsewhere."
        self.assertIsNone(validate_output(ordinary, "部分数据来自[1]提供的代码，部分来自其他来源。"))

    def test_variable_ownership_is_checked_in_a_caption_continuation(self):
        src = "on instance <b1>i</b1> of problem <b2>p</b2>."
        self.assertEqual(validate_output(src, "问题 <b1>i</b1> 在实例 <b2>p</b2> 上。"), "variable_role_changed")
        for target in ("在问题 <b2>p</b2> 的实例 <b1>i</b1> 上。",
                       "在第 <b1>i</b1> 个实例（属于问题 <b2>p</b2>）上。"):
            self.assertIsNone(validate_output(src, target))
        self.assertIsNone(validate_output("instance loss of problem size", "不同问题规模的实例损失"))
        other = "sample x from dataset D"
        self.assertIsNone(validate_output(other, "来自数据集 D 的样本 x。"))
        wrong = "问题 <b1>i</b1> 在实例 <b2>p</b2> 上。"
        result, missing = checked_batch([src], json.dumps([{"id": 0, "output": wrong}]))
        self.assertEqual(missing, 0)
        self.assertEqual(json.loads(result)[0]["output"], "问题 <b2>p</b2> 在实例 <b1>i</b1> 上。")

    def test_standalone_outcome_panel_cannot_invent_a_count(self):
        for prefix in ("(a) Losses under perturbation", "(b) Wins on held-out datasets"):
            self.assertEqual(validate_output(prefix, prefix[:3] + "在各数据集上的胜出次数"), "caption_panel_changed")
        self.assertIsNone(validate_output("(b) Wins on held-out datasets", "(b) 在留出数据集上的胜出情况"))
        self.assertIsNone(validate_output("(b) Number of wins on held-out datasets", "(b) 在留出数据集上的胜出次数"))

    def test_cheaper_in_a_price_comparison_preserves_the_reciprocal_and_qualifier(self):
        src = "At US$1.59 per run, X is roughly <b1>28</b1> times cheaper than Y."
        for good in ("每轮1.59美元，X的成本约为Y的1/<b1>28</b1>。",
                     "每轮1.59美元，X的成本约为Y的<b1>二十八</b1>分之一。"):
            self.assertIsNone(validate_output(src, good))
        for bad in ("每轮1.59美元，X比Y便宜约<b1>28</b1>倍。",
                    "每轮1.59美元，X的成本为Y的1/<b1>28</b1>。",
                    "每轮1.59美元，X的成本约下降了1/<b1>28</b1>。"):
            self.assertEqual(validate_output(src, bad), "cost_ratio_changed")
        contradiction = "A costs $10 versus $20 for B, roughly 6 times cheaper than B."
        self.assertEqual(validate_output(contradiction, "甲的成本约为乙的1/6。"), "source_cost_ratio_conflict")
        self.assertIsNone(validate_output("It is cheaper to sample than to enumerate.", "采样比枚举更省。"))
        source = "At US$1.59 each, A is roughly 28 times cheaper than Model B."
        bad = "成本约为Model B的1/28，又比Model B便宜约28倍。"
        self.assertEqual(validate_output(source, bad), "cost_ratio_changed")
        self.assertEqual(validate_output(source, "A的成本约为模型C的28分之一。"), "cost_ratio_changed")
        self.assertIsNone(validate_output(source, "A的成本约为模型B的28分之一。"))
        self.assertEqual(validate_output(source, "保留这项价格比较的双方：成本约为Model B的1/28。"), "prompt_echo")
        bad = "每个1.59美元，比 Model B 便宜约28倍。"
        result, missing = checked_batch([source], json.dumps([{"id": 0, "output": bad}]))
        self.assertEqual(missing, 0)
        self.assertEqual(json.loads(result)[0]["output"], "每个1.59美元，成本约为Model B的28分之一。")
        missed, missing = checked_batch([source], json.dumps([{"id": 0, "output": bad.replace("Model B", "Model C")}]))
        self.assertEqual(missing, 1)

    def test_caption_hints_stay_in_the_system_message(self):
        with FakeEngine(Path("unused")), patch("openai.OpenAI") as client:
            tr = make_translator(dict(DEFAULTS, qps=100000), "test")
            source = "Fig. 1: Sample x from dataset D."
            for prompt, is_batch in ((SINGLE_INPUT + source, False),
                                     (BATCH_INPUT + json.dumps([{"id": 0, "input": source}]), True)):
                tr._send(prompt, is_batch, False)
                messages = client.return_value.chat.completions.create.call_args.kwargs["messages"]
                self.assertEqual(messages[1], {"role": "user", "content": prompt})
                self.assertIn("分图", messages[0]["content"])
                self.assertIn("数据集 D", messages[0]["content"])

    def test_caption_without_selectable_text_is_reported_and_a_body_reference_is_skipped(self):
        import pymupdf
        with pymupdf.open() as src, pymupdf.open() as dst:
            for doc in (src, dst):
                page = doc.new_page()
                page.insert_text((30, 460), "Fig. 7.")
                page.draw_rect((40, 50, 230, 170), fill=(.5,.3,.4))
            self.assertEqual(audit_caption_page(src[0], dst[0]), [])
            issues = audit_caption_page(src[0], dst[0], [(50,172,220,189)], [(40,50,230,170)])
            self.assertEqual([item["reason"] for item in issues], ["figure_caption_no_text"])

    def test_caption_detects_isolated_original_word_ending(self):
        import pymupdf as fitz
        with fitz.open() as src, fitz.open() as out:
            head = "Figure 2: Connections among the problems addresse"
            src.new_page().insert_text((20, 100), head + "d", fontsize=10)
            page = out.new_page()
            page.insert_text((20, 100), "图2：问题之间的联系", fontname="china-s", fontsize=10)
            self.assertFalse(audit_caption_page(src[0], page))
            x = 20 + fitz.get_text_length(head, fontsize=10)
            page.insert_text((x, 100), "d", fontsize=10)
            self.assertEqual(audit_caption_page(src[0], page)[0]["reason"], "source_word_split_between_paragraphs")

    def test_final_pdf_matches_its_own_column_and_caption_body(self):
        import pymupdf
        def make(source, target_at_caption=True):
            d = pymupdf.open()
            page = d.new_page(width=360, height=360)
            if source:
                page.insert_text((18, 140), "Figure 2: Results", fontsize=10)
                page.insert_text((18, 205), "Figure 3 shows the trend.", fontsize=10)
            else:
                page.insert_text((195, 140), "图2：右栏提到本图。", fontname="china-s", fontsize=10)
                page.insert_text((18, 205), "图2：正文仍在引用。", fontname="china-s", fontsize=10)
                if target_at_caption:
                    page.insert_text((18, 139), "图2：实验结果。", fontname="china-s", fontsize=10)
            return d
        with make(True) as a, make(False, False) as missing, make(False) as good:
            issues = audit_caption_page(a[0], missing[0])
            self.assertEqual([(v["page"], v["type"]) for v in issues], [(1, "figure_caption_review")])
            self.assertEqual(audit_caption_page(a[0], good[0]), [])
