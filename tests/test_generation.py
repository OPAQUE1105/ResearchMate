import json
import unittest
import pytest
from streamlit.testing.v1 import AppTest

from conftest import select_supported
from core import database as db, rehearsal, task_manager as tm
from core.config import ROOT
from generation.page import _save_generated
from literature.evidence import create_abstract_evidence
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


def _open_writing():
    app = AppTest.from_file(ROOT / "app.py", default_timeout=20).run()
    app.button(key="workspace-nav:writing").click().run()
    assert not app.exception and not app.error
    return app


def _click(app, label):
    next(b for b in app.button if b.label == label).click().run()
    assert not app.exception and not app.error


def _fixture_task():
    task = tm.create_task("摘录联调")
    fixture = sample_task()
    for n, (p, e) in enumerate(zip(fixture.papers, fixture.evidence)):
        paper = replace(p, paper_id=f"local-{n}", pdf_path=None, sha256=None)
        task.papers.append(paper)
        task.evidence.append(create_abstract_evidence(task, paper.paper_id, e.text, e.text))
    return db.save_task(task)


def test_generate_edit_reopen_review_and_isolate(local_store):
    task = _fixture_task()
    app = _open_writing()
    _click(app, "模拟生成")
    saved = db.load_task(task.task_id)
    assert len(saved.drafts) == 2
    assert {ref for d in saved.drafts for ref in d.evidence_ids} == {e.evidence_id for e in task.evidence}
    app.main.radio[0].set_value("单篇摘要").run()
    _click(app, "模拟生成")
    assert db.load_task(task.task_id).drafts[-1].kind == "summary"
    app.button(key="workspace-nav:review").click().run()
    for draft in saved.drafts:
        select_supported(app)
        next(b for b in app.button if b.label == "批准此条" and not b.disabled
             and "yes:" + task.task_id + ":" + draft.draft_id in b.key).click().run()
    _click(app, "批准本次导出")
    assert rehearsal.export_word(task.task_id).startswith(b"PK")
    reopened = _open_writing()
    next(t for t in reopened.text_area if t.label == "观点 1").set_value("修订观点").run()
    _click(reopened, "保存修改")
    updated = tm.open_task(task.task_id)
    assert updated.drafts[0].claim == "修订观点"
    assert updated.drafts[0].version == 2 and updated.drafts[0].status == "pending"
    assert len(updated.approvals) == 1
    with pytest.raises(PermissionError):
        rehearsal.export_word(task.task_id)
    empty = tm.create_task("新任务")
    reopened.run()
    reopened.sidebar.selectbox[0].select(empty.task_id).run()
    assert not reopened.text_area and not reopened.get("download_button")
    reopened.sidebar.selectbox[0].select(task.task_id).run()
    assert reopened.session_state["workspace_page"] == "任务管理"
    reopened.button(key="workspace-nav:writing").click().run()
    assert any(t.value == "修订观点" for t in reopened.text_area)


def test_stale_generation_is_not_saved(local_store):
    task = _fixture_task()
    refs = tuple(e.evidence_id for e in task.evidence)
    req = build_request(task, "synthesis", refs, model="mock", endpoint="local://mock")
    newer = db.save_task(replace(task, name="已重命名"))
    with pytest.raises(RuntimeError):
        _save_generated(task, req)
    assert db.load_task(task.task_id) == newer


def test_live_page_never_generates_mock(local_store):
    task = tm.create_task("真实任务", mode="live")
    app = _open_writing()
    assert all(b.label != "模拟生成" for b in app.button)
    assert db.load_task(task.task_id) == task


def test_real_demo_pdfs_to_saved_drafts(local_store, monkeypatch):
    if not all((ROOT / p.pdf_path).is_file() for p in sample_task().papers):
        pytest.skip("未下载演示 PDF")
    from literature import pdf_parser
    for module in (db, pdf_parser):
        monkeypatch.setattr(module, "ROOT", ROOT)
    task = rehearsal.load_video_sources(tm.create_task("三篇实测"))
    app = _open_writing()
    _click(app, "模拟生成")
    result = tm.open_task(task.task_id)
    assert len(result.drafts) == 2
    assert {ref for d in result.drafts for ref in d.evidence_ids} == {e.evidence_id for e in task.evidence}


@pytest.mark.parametrize("changes", [
    {"title": "Another study"}, {"sha256": "0" * 64}, {"doi": "10.0000/other"},
    {"sha256": None, "pdf_path": None},
])
def test_mock_same_excerpt_from_different_paper_is_rejected(changes):
    task = sample_task()
    task.papers[0] = replace(task.papers[0], **changes)
    for kind, refs in (("summary", task.evidence[:1]), ("synthesis", task.evidence)):
        req = build_request(task, kind, tuple(e.evidence_id for e in refs),
                            model="mock", endpoint="local://mock")
        with pytest.raises(ValueError, match="模拟稿"):
            generate(req)


def test_mock_source_metadata_is_local_only():
    task = sample_task()
    paper = task.papers[0]
    ids = (task.evidence[0].evidence_id,)
    mock = build_request(task, "summary", ids, model="mock", endpoint="local://mock")
    real = build_request(replace(task, mode="live"), "summary", ids, model="qwen-plus", endpoint="test")
    assert paper.sha256 in mock.prompt and paper.doi in mock.prompt
    assert paper.sha256 not in real.prompt and paper.doi not in real.prompt


def test_mock_synthetic_summary_checks_source(local_store):
    task = rehearsal.create_sample()
    ids = (task.evidence[0].evidence_id,)
    req = build_request(task, "summary", ids, model="mock", endpoint="local://mock")
    assert task.drafts[0].claim in generate(req).text
    task.papers[0] = replace(task.papers[0], title="Another study")
    req = build_request(task, "summary", ids, model="mock", endpoint="local://mock")
    with pytest.raises(ValueError, match="模拟稿"):
        generate(req)


def test_mismatched_synthetic_source_does_not_prefill_manual_text(local_store):
    task = rehearsal.create_sample()
    task.papers[0] = replace(task.papers[0], title="Other paper", version=2)
    task.evidence.append(replace(task.evidence[0], evidence_id="other", paper_version=2))
    db.save_task(task)
    app = _open_writing()
    assert next(t for t in app.text_area if t.label == "综述观点").value == ""
