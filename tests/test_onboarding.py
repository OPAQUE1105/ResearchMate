"""用真实工作区组件验证引导，数据仅保存在临时目录。"""
from dataclasses import replace
from io import BytesIO

import pytest
from docx import Document
from streamlit.testing.v1 import AppTest

from core import database as db, onboarding, rehearsal, task_manager
from core.config import ROOT
from core.models import Draft, Evidence, Paper, Task


def _app():
    return AppTest.from_file(ROOT / "app.py", default_timeout=15).run()


def _click(app, key):
    app.button(key=key).click().run()
    assert not app.exception and not app.error


def _press(app, label):
    next(b for b in app.button if b.label == label).click().run()
    assert not app.exception and not app.error


def _visible(app, key):
    return any(b.key == key for b in app.button)


def test_guide_is_optional_and_isolated(local_store):
    app = _app()
    blank = db.load_task(app.session_state["current_task"])
    assert _visible(app, "guide-practice")
    _click(app, "guide-skip")
    app = _app()
    assert not _visible(app, "guide-practice")
    _click(app, "guide-open")
    _click(app, "guide-current")
    assert app.file_uploader and _visible(app, "guide-exit")
    _click(app, "guide-exit")
    assert db.load_task(blank.task_id) == blank
    assert len(db.list_tasks()) == 1
    _click(app, "guide-open")
    _click(app, "guide-practice")
    practice = app.session_state["current_task"]
    assert practice != blank.task_id
    app.sidebar.selectbox[0].select(blank.task_id).run()
    assert not _visible(app, "guide-exit") and not _visible(app, "guide-fill")
    _click(app, "guide-open")
    _click(app, "guide-practice")
    assert app.session_state["current_task"] == practice
    assert len(db.list_tasks()) == 2
    assert db.load_task(blank.task_id) == blank


def test_practice_needs_real_actions_to_export(local_store, monkeypatch):
    monkeypatch.setattr("generation.live.send", lambda *_: pytest.fail("练习不应调用模型"))
    original = task_manager.create_task("已有研究", mode="live")
    app = _app()
    _click(app, "guide-practice")
    key = app.session_state["current_task"]
    task = db.load_task(key)
    assert task.mode == "mock" and len(task.papers) == 1
    assert not task.evidence and not task.drafts and not task.approvals
    _click(app, "guide-fill")
    assert app.text_area[0].value == "The sample included 30 students."
    assert next(t.value for t in app.text_input if t.label == "摘录所在页") == "1"
    assert not any("default value" in warning.value for warning in app.warning)
    assert not db.load_task(key).evidence
    _press(app, "保存证据")
    assert onboarding.next_step(db.load_task(key)).number == 3
    _click(app, "guide-next")
    assert "30" in app.text_area[0].value
    _press(app, "保存为待审核观点")
    assert onboarding.next_step(db.load_task(key)).number == 4
    _click(app, "guide-next")
    check = next(r for r in app.radio if r.label == "原文支持程度")
    assert check.value == "pending"
    check.set_value("partial").run()
    assert next(b for b in app.button if b.label == "批准此条").disabled
    assert not _visible(app, "guide-finish")
    next(r for r in app.radio if r.label == "原文支持程度").set_value("full").run()
    _press(app, "批准此条")
    assert onboarding.next_step(db.load_task(key)).number == 5
    assert not app.get("download_button")
    _press(app, "批准本次导出")
    assert app.get("download_button") and _visible(app, "guide-finish")
    exported = Document(BytesIO(rehearsal.export_word(key)))
    assert any("30 students" in p.text for p in exported.paragraphs)
    _click(app, "guide-finish")
    assert not _visible(app, "guide-exit")
    assert not db.load_task(key).consents and db.load_task(original.task_id) == original
    assert not _visible(_app(), "guide-practice")


def test_deleted_practice_can_be_recreated(local_store):
    first = rehearsal.create_practice()
    with pytest.raises(RuntimeError, match="已有练习"):
        rehearsal.create_practice()
    assert len(list(local_store.parent.rglob("*.pdf"))) == 1
    task_manager.remove_task(first.task_id, confirmed=True)
    assert db.guide_state() == (True, None)
    assert not list(local_store.parent.rglob("*.pdf"))
    assert rehearsal.create_practice().task_id != first.task_id


def test_existing_live_task_can_follow_the_guide_by_hand(local_store, monkeypatch):
    import pymupdf

    monkeypatch.setattr("generation.live.send", lambda *_: pytest.fail("手写路径不应调用模型"))
    task = task_manager.create_task("独立阅读", mode="live")
    with pymupdf.open() as doc:
        doc.new_page().insert_text((70, 75), "The pilot ran for 12 days.")
        content = doc.tobytes()
    app = _app()
    _click(app, "guide-current")
    app.file_uploader[0].set_value(("reading.pdf", content, "application/pdf")).run()
    _press(app, "导入 PDF")
    _click(app, "guide-next")
    assert not _visible(app, "guide-fill")
    app.text_area[0].set_value("The pilot ran for 12 days.")
    _press(app, "保存证据")
    _click(app, "guide-next")
    next(r for r in app.radio if r.label == "撰写方式").set_value("自己写").run()
    _press(app, "加入本段引用")
    next(t for t in app.text_area if t.label == "段落正文").set_value("试点持续十二天。").run()
    _press(app, "保存为待审核段落")
    next(r for r in app.radio if r.label == "原文支持程度").set_value("full").run()
    _press(app, "确认这段")
    _click(app, "guide-next")
    _press(app, "确认本次正文")
    assert _visible(app, "guide-finish") and app.get("download_button")
    assert not db.load_task(task.task_id).consents
    assert db.list_tasks() == [(task.task_id, task.name)]


def test_guide_uses_valid_sources_and_only_body_paragraphs():
    paper = Paper("Test", "Lee", paper_id="p", pdf_path="data/uploads/test.pdf")
    source = Evidence("e", "p", 1, 1, "text")
    task = Task("t", "写作", mode="live", papers=[paper], evidence=[source])
    draft = Draft("d", 1, "text", ("e",))
    for other in (replace(draft, kind="summary"), replace(draft, status="rejected")):
        step = onboarding.next_step(replace(task, drafts=[other]))
        assert step.number == 3 and "自己写" in step.instruction
    task.drafts.append(draft)
    assert onboarding.next_step(task).target == "写作"
    assert onboarding.next_step(replace(task, mode="mock")).target == "review"
    task.drafts[0] = replace(draft, status="approved")
    assert onboarding.next_step(task).target == "export"
    task.papers[0] = replace(paper, version=2)
    assert onboarding.next_step(task).number == 2
    task.evidence.append(replace(source, evidence_id="e2", paper_version=2))
    assert onboarding.next_step(task).number == 4
