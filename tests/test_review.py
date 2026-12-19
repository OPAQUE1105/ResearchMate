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
    assert not any(b.key == "workspace-nav:review" for b in app.button)
    app.button(key="workspace-nav:writing").click().run()
    app.button(key="workspace-nav:review").click().run()
    assert app.session_state["workspace_page"] == "写作"
    assert not app.exception
    assert any(b.label == "导出当前版本" for b in app.get("download_button"))
    from review.page import _confirm_draft_download
    _confirm_draft_download(task.task_id, draft)
    app.get("segmented_control")[0].set_value("export").run()
    next(b for b in app.button if b.label == "批准当前综述并允许导出").click().run()
    assert not app.exception and not app.error
    assert any(b.label == "下载 Word" for b in app.get("download_button"))


def test_review_full_pdf_and_unsaved_edits(local_store, monkeypatch):
    import pymupdf
    from streamlit.testing.v1 import AppTest
    from core.config import ROOT
    from core.models import Metadata
    from literature.evidence import create_evidence
    from literature.pdf_parser import import_pdf_bytes

    task = create_task("原页审核", mode="live")
    with pymupdf.open() as document:
        document.new_page()
        page = document.new_page()
        page.insert_text((72, 72), "The evidence is on page two.")
        paper = import_pdf_bytes(task, Metadata("Sample", "Smith"), document.tobytes())
    task.papers.append(paper)
    item = create_evidence(task, paper.paper_id, 2, "The evidence is on page two.")
    task.evidence.append(item)
    draft = approval.create_manual_draft(task, "原观点", (item.evidence_id,))
    db.save_task(replace(task, drafts=[draft]))

    from review import page as review_page

    calls = []
    monkeypatch.setattr(review_page, "pdf_viewer", lambda pdf, **options: calls.append((pdf, options)))
    app = AppTest.from_file(ROOT / "app.py", default_timeout=15).run()
    assert not any(b.key == "workspace-nav:review" for b in app.button)
    app.button(key="workspace-nav:writing").click().run()
    app.button(key="workspace-nav:review").click().run()
    assert app.session_state["workspace_page"] == "写作"
    assert not app.exception
    pdf, options = calls[-1]
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        assert len(document) == 2
    from html import unescape
    import json, re
    def target():
        marker = next(block.value for block in app.html if "data-rm-pdf-target=" in block.value)
        return json.loads(unescape(re.search(r'data-rm-pdf-target="([^"]+)"', marker)[1]))
    first = target()
    assert first["page"] == 2 and first["marks"]
    assert all(0 <= x <= 1 for x in first["marks"][0])

    layout = "".join(block.value for block in app.html)
    assert "stSidebarCollapseButton" in layout
    assert 'id="rm-hide-review"' in layout
    next(button for button in app.button if button.label == "回到证据位置").click().run()
    assert calls[-1][1]["key"] == options["key"]
    assert target()["id"] != first["id"]
    assert target()["page"] == 2

    next(field for field in app.text_area if field.label == "观点正文").set_value("修订观点").run()
    assert any("未保存" in warning.value for warning in app.warning)
    assert next(b for b in app.get("download_button") if b.label == "导出当前版本").proto.disabled
    saved = db.load_task(task.task_id).drafts[0]
    assert (saved.claim, saved.status) == ("原观点", "pending")


def test_task_library_read_review_export(local_store):
    import pymupdf
    from streamlit.testing.v1 import AppTest
    from core.config import ROOT
    from literature.evidence import create_evidence
    from literature.pdf_parser import Metadata, import_pdf_bytes

    task = create_task("核对当前论文", mode="live")
    for title in ("Alpha", "Beta"):
        with pymupdf.open() as pdf:
            if title == "Beta":
                pdf.new_page()
            pdf.new_page().insert_text((72, 72), title)
            paper = import_pdf_bytes(task, Metadata(title, "Li"), pdf.tobytes())
        task.papers.append(paper)
        item = create_evidence(task, paper.paper_id, 2 if title == "Beta" else 1, title)
        task.evidence.append(item)
        task.drafts.append(approval.create_manual_draft(task, title, (item.evidence_id,)))
    db.save_task(task)
    app = AppTest.from_file(ROOT / "app.py", default_timeout=15).run()

    def click(label):
        next(b for b in app.button if b.label == label).click().run()
        assert not app.exception and not app.error

    click("整理文献")
    assert app.session_state["workspace_page"] == "文献与摘录"
    assert not {"review", "审核", "导出"} & set(app.segmented_control[0].options)
    app.button(key="workspace-nav:writing").click().run()
    assert app.session_state["workspace_page"] == "写作"
    next(b for b in app.button if b.key and ":locate:cited:" in b.key).click().run()
    assert app.session_state["workspace_page"] == "写作"
    assert any("data-rm-pdf-target" in node.value for node in app.html)
    assert any("Beta · 第 2 页" in node.value for node in app.caption)
    assert app.segmented_control[0].value == "write"
    click("返回证据列表")
    app.button(key="workspace-nav:review").click().run()
    assert app.text_area[0].value == "Beta"
    from review.page import _confirm_draft_download
    current = db.load_task(task.task_id)
    shown = next(d for d in current.drafts if d.claim == app.text_area[0].value)
    _confirm_draft_download(task.task_id, shown)
    app.run()
    app.segmented_control[0].set_value("export").run()
    assert not app.get("download_button")
    click("继续审核")
    assert app.text_area[0].value == "Alpha"
    from review.page import _confirm_draft_download
    current = db.load_task(task.task_id)
    shown = next(d for d in current.drafts if d.claim == app.text_area[0].value)
    _confirm_draft_download(task.task_id, shown)
    app.run()
    app.segmented_control[0].set_value("export").run()
    click("批准当前综述并允许导出")
    assert app.get("download_button")[0].label == "下载 Word"


def test_single_draft_word_keeps_bilingual_text_and_its_bibtex_key(local_store):
    from io import BytesIO
    from docx import Document
    from review.exporter import export_draft_docx
    from review.page import _confirm_draft_download

    task = sample("live")
    draft = replace(approval.create_manual_draft(task, "已保存的中文段落", ("e",)),
                    english="The saved English paragraph.")
    another = approval.create_manual_draft(task, "另一段绝不能导出", ("e",))
    task = db.save_task(replace(task, drafts=[draft, another]))
    document = Document(BytesIO(export_draft_docx(task.task_id, draft.draft_id, draft.version)))
    content = "\n".join(p.text for p in document.paragraphs)
    assert "已保存的中文段落" in content and "The saved English paragraph." in content
    assert "参考文献" in content and "BibTeX 键：" in content and "另一段绝不能导出" not in content
    _confirm_draft_download(task.task_id, draft)
    assert [d.status for d in db.load_task(task.task_id).drafts] == ["approved", "pending"]
    with pytest.raises(PermissionError):
        export_draft_docx(task.task_id, draft.draft_id, draft.version + 1)
