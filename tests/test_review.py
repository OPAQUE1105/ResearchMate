"""D 审核、授权及 Word 导出的回归测试。"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from docx import Document
import pytest

from conftest import mark_supported, select_supported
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
    task = db.save_task(approval.review_draft(mark_supported(task, draft.draft_id), draft.draft_id, approve=True))
    task = db.save_task(approval.approve_export(task))
    assert approval.can_export(task)
    export_docx(task.task_id, destination)
    assert "原始观点" in " ".join(p.text for p in Document(destination).paragraphs)
    task = db.save_task(approval.edit_draft(task, draft.draft_id, "修订观点", ("e",)))
    assert task.drafts[0].version == 2
    with pytest.raises(PermissionError):
        export_docx(task.task_id, destination)
    task = db.save_task(approval.review_draft(mark_supported(task, draft.draft_id), draft.draft_id, approve=True))
    task = db.save_task(approval.approve_export(task))
    export_docx(task.task_id, destination)
    assert "修订观点" in " ".join(p.text for p in Document(destination).paragraphs)


def test_stale_source(local_store):
    task = sample()
    draft = approval.create_manual_draft(task, "观点", ("e",))
    task = db.save_task(replace(task, drafts=[draft]))
    task = db.save_task(approval.review_draft(mark_supported(task, draft.draft_id), draft.draft_id, approve=True))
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
    with pytest.raises(PermissionError, match="预览不符"):
        consent.consume_for_send(request, {"messages": [{"content": "altered"}]})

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
    next(w for w in app.selectbox if w.label == "历史草稿").set_value(draft.draft_id).run()
    assert app.session_state["workspace_page"] == "写作"
    assert "审核" not in app.segmented_control[0].options
    assert not app.exception
    button = next(b for b in app.get("download_button") if b.label == "下载本段 Word")
    assert not button.proto.disabled
    assert db.load_task(task.task_id).drafts[0].status == "pending"
    assert next(b for b in app.button if b.label == "确认这段").disabled
    next(w for w in app.radio if w.label == "原文支持程度").set_value("partial").run()
    next(b for b in app.button if b.label == "保存核对进度").click().run()
    assert db.load_task(task.task_id).drafts[0].checks[0].support == "partial"
    assert next(b for b in app.button if b.label == "确认这段").disabled
    select_supported(app)
    next(b for b in app.button if b.label == "确认这段").click().run()
    assert db.load_task(task.task_id).drafts[0].status == "approved"
    next(b for b in app.button if b.label == "重新核对").click().run()
    assert next(w for w in app.radio if w.label == "原文支持程度").value == "pending"
    assert next(b for b in app.button if b.label == "确认这段").disabled
    select_supported(app)
    next(b for b in app.button if b.label == "确认这段").click().run()
    app.get("segmented_control")[0].set_value("export").run()
    next(b for b in app.button if b.label == "确认本次正文").click().run()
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
    next(w for w in app.selectbox if w.label == "历史草稿").set_value(draft.draft_id).run()
    next(b for b in app.button if b.key and ":locate:cited:" in b.key).click().run()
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

    assert any(field.label == "中文" for field in app.text_area)
    next(b for b in app.button if b.label == "返回证据列表").click().run()
    next(b for b in app.button if b.key and ":locate:cited:" in b.key).click().run()
    assert calls[-1][1]["key"] == options["key"]
    assert target()["id"] != first["id"]
    assert target()["page"] == 2

    next(field for field in app.text_area if field.label == "中文").set_value("修订观点").run()
    assert any("未保存" in warning.value for warning in app.warning)
    assert next(b for b in app.get("download_button") if b.label == "下载本段 Word").proto.disabled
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
    next(w for w in app.selectbox if w.label == "历史草稿").set_value(task.drafts[-1].draft_id).run()
    assert app.session_state["workspace_page"] == "写作"
    next(b for b in app.button if b.key and ":locate:cited:" in b.key).click().run()
    assert app.session_state["workspace_page"] == "写作"
    assert any("data-rm-pdf-target" in node.value for node in app.html)
    assert any("Beta · 第 2 页" in node.value for node in app.caption)
    assert app.segmented_control[0].value == "write"
    click("返回证据列表")
    assert next(t for t in app.text_area if t.label == "中文").value == "Beta"
    select_supported(app)
    click("确认这段")
    app.segmented_control[0].set_value("export").run()
    assert not app.get("download_button")
    click("回到待确认段落")
    assert next(t for t in app.text_area if t.label == "中文").value == "Alpha"
    select_supported(app)
    click("确认这段")
    app.segmented_control[0].set_value("export").run()
    click("确认本次正文")
    assert [b.label for b in app.get("download_button")] == ["下载 Word", "下载整篇参考文献 .bib"]


def test_single_draft_word_keeps_bilingual_text_and_complete_bibtex(local_store):
    from io import BytesIO
    from docx import Document
    from review.exporter import export_draft_bib, export_draft_docx

    task = sample("live")
    draft = replace(approval.create_manual_draft(task, "已保存的中文段落", ("e",)),
                    english="The saved English paragraph.")
    another = approval.create_manual_draft(task, "另一段绝不能导出", ("e",))
    task = db.save_task(replace(task, drafts=[draft, another]))
    document = Document(BytesIO(export_draft_docx(task.task_id, draft.draft_id, draft.version)))
    content = "\n".join(p.text for p in document.paragraphs)
    assert "已保存的中文段落" in content and "The saved English paragraph." in content
    assert "未审核草稿" in content and "P01.01 → E01 · 未核对" in content
    assert "摘要（无物理页码）" in content and "Source sentence" in content
    assert "参考文献" in content and "BibTeX" in content and "另一段绝不能导出" not in content
    assert "BibTeX 键：" not in content
    assert export_draft_bib(task.task_id, draft.draft_id, draft.version).decode().strip() in content
    assert "author = {" in content and "title = {" in content
    assert [d.status for d in db.load_task(task.task_id).drafts] == ["pending", "pending"]
    assert not db.load_task(task.task_id).approvals
    with pytest.raises(PermissionError):
        export_draft_docx(task.task_id, draft.draft_id, draft.version + 1)


def test_full_bib_matches_word_keys_and_respects_export_scope(local_store):
    from review.exporter import export_bib, export_draft_bib, _bib_key

    task = sample("live")
    record = replace(task.papers[0], paper_id="p-bib", title="A {3D} Model & Its Evidence",
                     author="Jin Pan; Doe, Jane", year=2024, venue="Example Journal",
                     doi="https://doi.org/10.1000/example", url="https://example.org/a_b",
                     volume="4", issue="2", pages="15–31")
    item = Evidence("e-bib", record.paper_id, record.version, None, "A separate source sentence", "abstract")
    task = db.save_task(replace(task, papers=[*task.papers, record], evidence=[*task.evidence, item]))
    draft = approval.create_manual_draft(task, "需要证据的正文", ("e-bib",))
    extra = replace(approval.create_manual_draft(task, "另一段", ("e",)), kind="summary")
    task = db.save_task(replace(task, drafts=[draft, extra]))
    snippet = export_draft_bib(task.task_id, draft.draft_id, draft.version).decode()
    assert f"@article{{{_bib_key(record)}," in snippet
    assert snippet.count("@") == 1 and _bib_key(task.papers[0]) not in snippet
    assert r"title = {{A \{3D\} Model \& Its Evidence}}" in snippet
    assert "author = {Jin Pan and Doe, Jane}" in snippet
    for field, value in {"year": "2024", "journal": "Example Journal", "volume": "4",
                         "number": "2", "pages": "15--31", "doi": "10.1000/example",
                         "url": "https://example.org/a_b"}.items():
        assert f"{field} = {{{value}}}" in snippet
    with pytest.raises(PermissionError):
        export_bib(task.task_id)
    with pytest.raises(PermissionError):
        export_draft_bib(task.task_id, draft.draft_id, draft.version + 1)
    task = db.save_task(approval.review_draft(mark_supported(task, draft.draft_id), draft.draft_id, approve=True))
    task = db.save_task(approval.approve_export(task))
    assert export_bib(task.task_id).decode() == snippet
    from tempfile import TemporaryDirectory
    from pathlib import Path
    with TemporaryDirectory() as folder:
        document = Document(export_docx(task.task_id, Path(folder) / "ResearchMate.docx"))
        assert snippet.strip() in [p.text for p in document.paragraphs]
