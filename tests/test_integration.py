"""接口、真实页面、独立进程重启和离线彩排。"""
from io import BytesIO
import json
import subprocess
import sys
import unittest

from docx import Document
import pytest
from streamlit.testing.v1 import AppTest

from conftest import mark_supported, select_supported
from core import database as db, rehearsal, task_manager as tm
from core.config import DEMO_FILE, ROOT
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


def _click(app, label):
    next(button for button in app.button if button.label == label).click().run()
    assert not app.exception and not app.error


def test_task_navigation_and_offline_review(local_store):
    app = AppTest.from_file(ROOT / "app.py", default_timeout=15).run()
    assert not app.exception
    empty = app.session_state["current_task"]
    _click(app, "打开单篇合成样例")
    sample = app.session_state["current_task"]
    assert sample != empty
    app.button(key="workspace-nav:writing").click().run()
    _click(app, "保存为待审核观点")
    app.button(key="workspace-nav:review").click().run()
    select_supported(app)
    _click(app, "批准此条")
    _click(app, "批准本次导出")
    assert app.get("download_button")
    assert len(db.load_task(sample).approvals) == 2
    app.sidebar.selectbox[0].select(empty).run()
    assert not app.get("download_button") and not app.text_area
    app.button(key="workspace-nav:tasks").click().run()
    assert not db.load_task(empty).papers
    next(field for field in app.text_input if field.label == "任务名称").set_value("下一项课题")
    _click(app, "创建并打开")
    new_id = app.session_state["current_task"]
    assert db.load_task(new_id).name == "下一项课题"
    assert not db.load_task(new_id).evidence
    app.sidebar.selectbox[0].select(sample).run()
    assert len(db.load_task(sample).approvals) == 2
    assert len([b for b in app.button if b.label == "删除任务"]) == 3
    app.checkbox(key=f"delete:{sample}").check().run()
    app.button(key=f"remove:{sample}").click().run()
    assert sample not in dict(db.list_tasks())
    assert app.session_state["current_task"] == new_id


def test_single_pdf_edit_invalidates_and_reapproval_restores_export(local_store):
    task = rehearsal.create_sample()
    refs = task.drafts[0].evidence_ids
    task = rehearsal.add_claim(task, "原文记录了学生人数。", refs)
    draft = task.drafts[-1]
    with pytest.raises(PermissionError):
        rehearsal.export_word(task.task_id)
    task = rehearsal.review_claim(mark_supported(task, draft.draft_id), draft.draft_id, draft.claim, approve=True)
    task = rehearsal.approve_export(task)
    result = Document(BytesIO(rehearsal.export_word(task.task_id)))
    text = "\n".join(p.text for p in result.paragraphs)
    assert draft.claim in text and task.drafts[0].claim not in text
    edited = "样例共纳入 30 名学生。"
    task = rehearsal.review_claim(task, draft.draft_id, edited, approve=True)
    assert task.drafts[-1].version == 2 and not task.approvals
    with pytest.raises(PermissionError):
        rehearsal.export_word(task.task_id)
    task = rehearsal.review_claim(mark_supported(task, draft.draft_id), draft.draft_id, edited, approve=True)
    rehearsal.approve_export(task)
    assert edited in Document(BytesIO(rehearsal.export_word(task.task_id))).paragraphs[2].text


def test_missing_video_papers_do_not_partially_save(local_store):
    task = tm.create_task("blank")
    with pytest.raises(ValueError):
        rehearsal.load_video_sources(task)
    assert db.load_task(task.task_id) == task


def test_process_restart_and_isolation(tmp_path):
    path = tmp_path / "restart.sqlite3"
    writer = """
from core import database as db, task_manager as tm
from core.models import Paper, Evidence, Draft, Approval, Consent
import sys
db.init_db(sys.argv[1])
task = tm.create_task('saved')
task.papers.append(Paper('Test', 'Li', paper_id='P'))
task.evidence.append(Evidence('E', 'P', 1, None, 'abstract text', 'abstract'))
task.drafts.append(Draft('D', 1, 'claim', ('E',), status='approved'))
task.approvals.extend([Approval(task.task_id, 'stamp', 'D', 1), Approval(task.task_id, 'export')])
task.consents.append(Consent(task.task_id, 'R', 'fingerprint'))
db.save_task(task)
tm.create_task('empty')
"""
    reader = """
from core import database as db, task_manager as tm
from core.models import Task
import sys
db.init_db(sys.argv[1])
ids = {name: key for key, name in db.list_tasks()}
task = tm.open_task(ids['saved'])
assert task.revision == 2 and task.papers[0].paper_id == task.evidence[0].paper_id
assert task.drafts[0].evidence_ids == (task.evidence[0].evidence_id,)
assert task.drafts[0].status == 'approved' and len(task.approvals) == 2
assert task.consents[0].status == 'pending'
assert tm.open_task(ids['empty']) == Task(ids['empty'], 'empty', revision=1)
"""
    for script in (writer, reader):
        subprocess.run([sys.executable, "-c", script, str(path)], cwd=ROOT, check=True, timeout=30)


def test_three_paper_rehearsal_after_restart(tmp_path, monkeypatch):
    sample = json.loads(rehearsal.VIDEO_SAMPLE.read_text(encoding="utf-8"))
    if not all((ROOT / p["pdf_path"]).is_file() for p in sample["papers"]):
        pytest.skip("请先执行 samples/papers/video-physics/fetch_papers.py")
    path = tmp_path / "three.sqlite3"
    monkeypatch.setattr(db, "_path", path)
    db.init_db(path)
    task = rehearsal.load_video_sources(tm.create_task("从空任务开始"))
    refs = tuple(e.evidence_id for e in task.evidence)
    claim = rehearsal.suggested_claim(task, refs)
    task = rehearsal.add_claim(task, claim, refs)
    task = rehearsal.review_claim(mark_supported(task, task.drafts[0].draft_id), task.drafts[0].draft_id, claim, approve=True)
    task = rehearsal.approve_export(task)
    sample_copy = rehearsal.create_complete_sample()
    assert not set(refs).intersection(e.evidence_id for e in sample_copy.evidence)
    tm.remove_task(sample_copy.task_id, confirmed=True)
    reader = """
from core import database as db, task_manager as tm, rehearsal
from literature.evidence import resolve_evidence
from docx import Document
from io import BytesIO
import sys
db.init_db(sys.argv[1])
t = tm.open_task(sys.argv[2])
assert t.revision == 5 and len(t.approvals) == 2
assert [resolve_evidence(t, i)[1].page for i in t.drafts[0].evidence_ids] == [2, 13, 1]
doc = Document(BytesIO(rehearsal.export_word(t.task_id)))
assert t.drafts[0].claim in doc.paragraphs[2].text
assert all(e.text in [p.text for p in doc.paragraphs] for e in t.evidence)
"""
    subprocess.run([sys.executable, "-c", reader, str(path), task.task_id], cwd=ROOT, check=True, timeout=45)


def test_uploaded_pdf_to_word_across_browser_sessions(local_store):
    import pymupdf

    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.new_page().insert_text((72, 72), "A test sentence from page two.")
        data = pdf.tobytes()
    app = AppTest.from_file(ROOT / "app.py", default_timeout=15).run()
    task_id = app.session_state["current_task"]
    app.button(key="workspace-nav:sources").click().run()
    app.file_uploader[0].set_value(("sample.pdf", data, "application/pdf")).run()
    _click(app, "导入 PDF")
    _click(app, "打开")
    app.number_input[0].set_value(2).run()
    app.text_area[0].set_value("A test sentence from page two.")
    _click(app, "保存证据")
    app.button(key="workspace-nav:writing").click().run()
    app.text_area[0].set_value("第二页包含一条测试句。")
    _click(app, "保存为待审核观点")

    reopened = AppTest.from_file(ROOT / "app.py", default_timeout=15).run()
    assert reopened.session_state["current_task"] == task_id
    reopened.button(key="workspace-nav:writing").click().run()
    reopened.button(key="workspace-nav:review").click().run()
    assert not reopened.get("download_button")
    assert reopened.text_area[0].value == "第二页包含一条测试句。"
    select_supported(reopened)
    _click(reopened, "批准此条")
    _click(reopened, "批准本次导出")
    assert reopened.get("download_button")
    doc = Document(BytesIO(rehearsal.export_word(task_id)))
    assert "第二页包含一条测试句。" in doc.paragraphs[2].text
    assert "第 2 页" in doc.paragraphs[2].text
    assert any("sample" in p.text for p in doc.paragraphs)
