"""骨架检查。功能实现后补充端到端测试。"""
import json
import unittest

from core.config import DEMO_FILE
from core import page as core
from literature import page as literature
from generation import page as generation
from review import page as review


class ScaffoldTests(unittest.TestCase):
    def test_page_entries(self):
        for module in (core, literature, generation, review):
            self.assertTrue(callable(module.render))

    def test_sample_links(self):
        data = json.loads(DEMO_FILE.read_text(encoding="utf-8"))
        self.assertEqual(data["mode"], "mock")
        sources = {(p["paper_id"], p["version"]) for p in data["papers"]}
        evidence = {e["evidence_id"] for e in data["evidence"]}
        for item in data["evidence"]:
            self.assertIn((item["paper_id"], item["paper_version"]), sources)
            self.assertGreaterEqual(item["page"], 1)
        for draft in data["drafts"]:
            self.assertTrue(draft["evidence_ids"])
            self.assertTrue(set(draft["evidence_ids"]) <= evidence)
            self.assertEqual(draft["status"], "pending")
