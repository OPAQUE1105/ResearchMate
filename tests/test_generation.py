import json
import unittest
from importlib.util import find_spec
from dataclasses import replace
from itertools import combinations
from unittest.mock import patch

from core.models import Approval
from generation.page import save_changes
from generation.prompts import build_request
from generation.qwen_client import generate, sample_task
from generation.summary import parse_summary
from generation.synthesis import parse_synthesis


class GenerationTests(unittest.TestCase):
    def setUp(self):
        self.task = sample_task()
        self.ids = tuple(e.evidence_id for e in self.task.evidence)

    def request(self, kind, ids):
        return build_request(self.task, kind, ids, model="mock", endpoint="local://mock")

    @patch("socket.socket.connect", side_effect=AssertionError("unexpected network"))
    def test_three_summaries(self, _):
        for i, word in zip(self.ids, ["四倍", "语义对齐", "参考轨迹"]):
            req = self.request("summary", (i,))
            result = generate(req)
            self.assertIsNone(result.input_tokens)
            draft = parse_summary(self.task, req, result)
            self.assertIn(word, draft.claim)
            self.assertEqual(draft.evidence_ids, (i,))
            self.assertEqual((draft.version, draft.origin, draft.status), (1, "mock", "pending"))

    def test_all_combinations(self):
        for ids in [*combinations(self.ids, 2), self.ids[::-1]]:
            req = self.request("synthesis", ids)
            drafts = parse_synthesis(self.task, req, generate(req))
            self.assertEqual({i for d in drafts for i in d.evidence_ids}, set(ids))
            for i in set(self.ids) - set(ids):
                self.assertNotIn(i, req.prompt)

    def test_invalid_selection(self):
        for kind, ids in [("summary", ()), ("summary", self.ids), ("summary", ("bad",)),
                          ("synthesis", self.ids[:1]), ("synthesis", self.ids[:1] * 2)]:
            with self.assertRaises(ValueError):
                self.request(kind, ids)

    def test_invalid_output(self):
        req = self.request("synthesis", self.ids[:2])
        result = generate(req)
        for ids in [[], ["bad"], self.ids, self.ids[:1], self.ids[:1] * 2]:
            text = json.dumps({"claims": [{"claim": "观点", "evidence_ids": ids}]})
            with self.assertRaises(ValueError):
                parse_synthesis(self.task, req, replace(result, text=text))
        for bad in [replace(result, request_id="other"), replace(result, text="invalid")]:
            with self.assertRaises(ValueError):
                parse_synthesis(self.task, req, bad)
        self.assertFalse(self.task.drafts)

    def test_stale_source(self):
        req = self.request("synthesis", self.ids)
        result = generate(req)
        self.task.papers[0] = replace(self.task.papers[0], version=2)
        with self.assertRaises(ValueError):
            parse_synthesis(self.task, req, result)

    def test_live_and_unmatched_blocked(self):
        req = self.request("summary", self.ids[:1])
        with self.assertRaises(PermissionError):
            generate(replace(req, mode="live"))
        self.task.evidence[0] = replace(self.task.evidence[0], text="other")
        with self.assertRaises(ValueError):
            generate(self.request("summary", self.ids[:1]))

    def test_edit_and_invalidation(self):
        req = self.request("summary", self.ids[:1])
        draft = replace(parse_summary(self.task, req, generate(req)), status="approved")
        self.task.drafts.append(draft)
        self.task.approvals.extend([Approval(self.task.task_id, "hash", draft.draft_id, 1),
                                    Approval(self.task.task_id, "final")])
        with self.assertRaises(ValueError):
            save_changes(self.task, {draft.draft_id: " "})
        updated = save_changes(self.task, {draft.draft_id: "修订"})
        self.assertEqual(updated.drafts[0], replace(draft, claim="修订", status="pending", version=2))
        self.assertFalse(updated.approvals)
        self.assertEqual(self.task.drafts[0], draft)


@unittest.skipUnless(find_spec("streamlit"), "未安装 Streamlit，跳过页面交互测试")
class WritingPageTests(unittest.TestCase):
    def test_generate_edit_and_switch(self):
        from streamlit.testing.v1 import AppTest
        from core.config import ROOT

        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=15).run()
        app.sidebar.radio[0].set_value("AI 写作").run()
        self.assertFalse(app.exception)
        app.button[0].click().run()
        self.assertEqual(len(app.text_area), 2)
        app.text_area[0].set_value("更改后的观点").run()
        app.button[1].click().run()
        self.assertEqual(app.text_area[0].value, "更改后的观点")
        self.assertTrue(any("v2" in c.value for c in app.caption))
        app.main.radio[0].set_value("单篇摘要").run()
        app.button[0].click().run()
        self.assertEqual(len(app.text_area), 3)
        app.sidebar.radio[0].set_value("任务管理").run()
        app.sidebar.radio[0].set_value("AI 写作").run()
        self.assertFalse(app.exception)
        self.assertEqual(app.text_area[0].value, "更改后的观点")
