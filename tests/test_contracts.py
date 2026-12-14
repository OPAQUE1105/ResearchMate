"""检查交接约定，不调用网络或数据库，也不要求业务函数维持占位状态。"""
import ast
import importlib
import inspect
import json
import re
import unittest
from typing import get_type_hints

from core.config import DEMO_FILE, ROOT
from core.models import Approval, Consent, Draft, Evidence, Paper, Task


class ContractTests(unittest.TestCase):
    def test_demo_can_build_task(self):
        data = json.loads(DEMO_FILE.read_text(encoding="utf-8"))
        for key, cls in (("papers", Paper), ("evidence", Evidence),
                         ("consents", Consent), ("approvals", Approval)):
            data[key] = [cls(**row) for row in data[key]]
        data["drafts"] = [
            Draft(**{**row, "evidence_ids": tuple(row["evidence_ids"])})
            for row in data["drafts"]
        ]
        task = Task(**data)
        self.assertTrue(task.drafts)
        self.assertTrue(task.evidence)
        self.assertTrue(task.papers)
        self.assertEqual(task.mode, "mock")
        self.assertEqual(task.drafts[0].origin, "mock")

    def test_independent_tasks(self):
        first = Task("T1", "A")
        second = Task("T2", "B")
        for key in ("papers", "evidence", "drafts", "approvals", "consents"):
            self.assertIsNot(getattr(first, key), getattr(second, key))

    def test_page_signatures(self):
        for name in ("core", "literature", "generation", "review"):
            render = importlib.import_module(name + ".page").render
            inspect.signature(render).bind("T01")
            self.assertEqual(get_type_hints(render), {"task_id": str, "return": type(None)})

    def test_documented_interfaces(self):
        text = (ROOT / "docs/README.md").read_text(encoding="utf-8")
        sections = re.split(r"^### \[([\w/]+)\.py\].*$", text, flags=re.M)
        self.assertGreater(len(sections), 1)
        for path, section in zip(sections[1::2], sections[2::2]):
            module = importlib.import_module(path.replace("/", "."))
            signatures = re.findall(r"^- `([^`]+)`", section, flags=re.M)
            self.assertTrue(signatures, path)
            for signature in signatures:
                name = signature.split("(")[0]
                with self.subTest(path=path, function=name):
                    fn = getattr(module, name)
                    annotations = get_type_hints(fn)
                    self.assertIn("return", annotations)
                    expected = ast.parse("def " + signature + ": pass").body[0]
                    actual = ast.parse(inspect.getsource(fn)).body[0]
                    self.assertEqual(ast.dump(actual.args), ast.dump(expected.args))
                    self.assertEqual(ast.dump(actual.returns), ast.dump(expected.returns))

    def test_local_links(self):
        for doc in [ROOT / "README.md", *(ROOT / "docs").glob("*.md")]:
            for link in re.findall(r"\]\(([^)]+)\)", doc.read_text(encoding="utf-8")):
                if "://" not in link:
                    self.assertTrue((doc.parent / link.split("#")[0]).exists(), link)
