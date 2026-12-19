"""D 审核、授权及 Word 导出的回归测试。"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from docx import Document
import pytest

from core import database as db
from core.models import Evidence, Paper
from core.task_manager import create_task
from generation.prompts import build_request
from review import approval, consent
from review.citation import format_citation, format_reference
from review.exporter import export_docx


def sample(mode="mock"):
    task = create_task("测试综述", mode=mode)
    task.papers = [Paper("Article", "Jane Smith; Peter Jones", 2024, paper_id="p")]
    task.evidence = [Evidence("e", "p", 1, None, "Source sentence", "abstract")]
    return db.save_task(task)


def test_approval_export_edit_reapprove(local_store, tmp_path):
    task = sample()
    draft = approval.create_manual_draft(task, "原始观点", ("e",))
    task = db.save_task(replace(task, drafts=[draft]))
    destination = tmp_path / "review.docx"
    with pytest.raises(PermissionError):
        export_docx(task.task_id, destination)
    task = db.save_task(approval.review_draft(task, draft.draft_id, approve=True))
    task = db.save_task(approval.approve_export(task))
    assert approval.can_export(task)
    export_docx(task.task_id, destination)
    assert "原始观点" in " ".join(p.text for p in Document(destination).paragraphs)
    task = db.save_task(approval.edit_draft(task, draft.draft_id, "修订观点", ("e",)))
    assert task.drafts[0].version == 2
    with pytest.raises(PermissionError):
        export_docx(task.task_id, destination)
    task = db.save_task(approval.review_draft(task, draft.draft_id, approve=True))
    task = db.save_task(approval.approve_export(task))
    export_docx(task.task_id, destination)
    assert "修订观点" in " ".join(p.text for p in Document(destination).paragraphs)


def test_stale_source(local_store):
    task = sample()
    draft = approval.create_manual_draft(task, "观点", ("e",))
    task = db.save_task(replace(task, drafts=[draft]))
    task = db.save_task(approval.review_draft(task, draft.draft_id, approve=True))
    task = db.save_task(approval.approve_export(task))
    task = db.save_task(replace(task, papers=[replace(task.papers[0], version=2)]))
    assert not approval.can_export(task)
    assert not approval.invalidate_stale(task).approvals


def test_atomic_consent(local_store):
    task = sample("live")
    request = build_request(task, "summary", ("e",), model="qwen-plus", endpoint="https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions")
    consent.preview_request(request)
    consent.decide_consent(request, allow=True)
    with pytest.raises(PermissionError):
        consent.consume_consent(replace(request, model="qwen-max"))

    def attempt(_):
        try:
            return consent.consume_consent(request).status
        except PermissionError:
            return "blocked"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, range(2))) == ["blocked", "consumed"]


def test_citations():
    paper = Paper("Article", "Jane Smith; Peter Jones", 2024, paper_id="p",
                  doi="10.1234/example", venue="Journal", volume="2", issue="1", pages="10–20")
    assert format_citation(paper) == "(Smith & Jones, 2024)"
    assert format_reference(paper) == "Smith, J., & Jones, P. (2024). Article. Journal, 2(1), 10–20. https://doi.org/10.1234/example"
    missing = Paper("Untitled", "", paper_id="m")
    assert format_citation(missing) == "(“Untitled”, n.d.)"


def test_review_page(local_store):
    from streamlit.testing.v1 import AppTest
    from core.config import ROOT

    task = sample("live")
    draft = approval.create_manual_draft(task, "待审核观点", ("e",))
    db.save_task(replace(task, drafts=[draft]))
    app = AppTest.from_file(ROOT / "app.py", default_timeout=15).run()
    app.sidebar.radio[0].set_value("审核与导出").run()
    assert not app.exception
    next(b for b in app.button if b.label == "批准当前版本").click().run()
    next(b for b in app.button if b.label == "批准当前综述并允许导出").click().run()
    assert not app.exception and not app.error
    assert any(b.label == "下载 Word" for b in app.get("download_button"))
