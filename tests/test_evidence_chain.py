"""观点级审核、比较覆盖范围和 Word 双向回查。"""
from dataclasses import replace
import json

import pytest
from docx import Document

from conftest import mark_supported
from core import claims, database as db, task_manager
from core.models import Draft, Evidence, GenerationResult, Paper
from generation import page
from generation.prompts import build_request
from generation.synthesis import parse_synthesis
from review import approval
from review.exporter import export_docx


@pytest.fixture
def sources(local_store):
    task = task_manager.create_task("比较三篇", mode="live")
    task.papers = [Paper(f"Study {i}", "Li", 2024, paper_id=f"p{i}") for i in range(1, 4)]
    task.evidence = [Evidence(f"e{i}", f"p{i}", 1, None, f"Original quote {i}.", "abstract")
                     for i in range(1, 4)]
    return db.save_task(task)


def test_partial_support_missing_evidence_and_reopening_block_export(sources, tmp_path):
    draft = Draft("d", 1, "仅在样本中提高了 1.5%。并未超过基线。", ("e1", "e2"),
                  english="It rose 1.5% only in the sample. It did not exceed baseline.")
    task = db.save_task(replace(sources, drafts=[draft]))
    first, second = claims.checks_for(draft)
    assert "1.5%" in first.english
    assert "数值和单位" in claims.reminders(first)
    assert "实验条件和适用范围" in claims.reminders(first)
    assert "否定和方向" in claims.reminders(second)
    assert "比较对象和基线" in claims.reminders(second)
    with pytest.raises(ValueError, match="逐条"):
        approval.review_draft(task, "d", approve=True)
    first = replace(first, evidence_ids=("e1",), support="full")
    second = replace(second, evidence_ids=("e2",))
    for status in ("none", "partial", "pending"):
        task = db.save_task(claims.assign_checks(task, "d", [first, replace(second, support=status)]))
        task = db.load_task(task.task_id)
        assert task.drafts[0].checks[1].support == status
        with pytest.raises(ValueError, match="完全支持"):
            approval.review_draft(task, "d", approve=True)
        with pytest.raises(PermissionError):
            approval.approve_export(task)
    with pytest.raises(ValueError, match="无效"):
        claims.assign_checks(task, "d", [first, replace(second, evidence_ids=("e3",))])
    with pytest.raises(ValueError, match="不一致"):
        claims.assign_checks(task, "d", [first])
    checked = claims.assign_checks(task, "d", [first, replace(second, evidence_ids=("e1",), support="full")])
    with pytest.raises(ValueError, match="未关联"):
        approval.review_draft(checked, "d", approve=True)
    checked = mark_supported(task, "d")
    final = db.save_task(approval.approve_export(approval.review_draft(checked, "d", approve=True)))
    assert approval.can_export(final)
    reset = db.save_task(claims.assign_checks(final, "d", [first, second]))
    assert reset.drafts[0].status == "pending" and not reset.approvals
    with pytest.raises(PermissionError):
        export_docx(task.task_id, tmp_path / "blocked.docx")


def test_cross_paper_response_and_word_keep_individual_links(sources, tmp_path, monkeypatch):
    ids = ("e1", "e2", "e3")
    opts = dict(model="local", endpoint="local://test", intent="比较三篇论文", include_context=False)
    with pytest.raises(ValueError, match="论文数量"):
        build_request(sources, "synthesis", ids[:2], **opts)
    req = build_request(sources, "synthesis", ids, **opts)
    assert req.required_papers == ("p1", "p2", "p3")
    change = dict(opts, intent="直接在同一段已有草稿上应用最新修改要求：比较三篇论文")
    assert build_request(sources, "synthesis", ids, **change).required_papers == req.required_papers
    rows = [{"claim": f"第{i}项。", "english": f"Result {i}.", "evidence_ids": [ref]}
            for i, ref in enumerate(ids, 1)]

    def response(items):
        return GenerationResult(req.request_id, json.dumps({"claims": items}), 0)

    for subset in (rows[:1], rows[:2]):
        with pytest.raises(ValueError, match="Study 3"):
            parse_synthesis(sources, req, response(subset))
    monkeypatch.setattr(page, "generate", lambda request: response(rows))
    task = page._save_generated(sources, req)
    draft, = db.load_task(task.task_id).drafts
    assert draft.required_papers == req.required_papers
    assert [c.evidence_ids for c in draft.checks] == [(i,) for i in ids]
    shortened = approval.edit_draft(task, draft.draft_id, "只引用两项。", ids[:2])
    with pytest.raises(ValueError, match="覆盖"):
        approval.review_draft(mark_supported(shortened, draft.draft_id), draft.draft_id, approve=True)

    task.drafts.append(Draft("again", 1, "另一个角度。", ("e1",)))
    task.drafts.append(Draft("excluded", 1, "不导出的内容。", ("e2",), status="rejected"))
    for did in (draft.draft_id, "again"):
        task = approval.review_draft(mark_supported(task, did), did, approve=True)
    task = db.save_task(approval.approve_export(task))
    doc = Document(export_docx(task.task_id, tmp_path / "trace.docx"))
    words = "\n".join(p.text for p in doc.paragraphs)
    assert "未审核草稿" not in words and "不导出的内容" not in words
    assert "P01 · 段落 v1 · E01、E02、E03" in words
    assert "来源 v1 · 摘要（无物理页码） · 关联观点 P01.01、P02.01" in words
    for i in range(1, 4):
        assert f"P01.0{i} → E0{i} · 完全支持" in words
        assert f"E0{i} · Study {i}" in words and f"Result {i}." in words
        assert words.count(f"Original quote {i}.") == 1
    assert "Li, 2024a" in words and "Li, 2024b" in words and "Li, 2024c" in words


def test_mismatched_bilingual_sentences_must_both_be_reviewed(sources):
    draft = Draft("d", 1, "只有一句。", ("e1",), english="One. Two.")
    points = claims.split_checks(draft)
    assert [(p.text, p.english) for p in points] == [("只有一句。", ""), ("", "One."), ("", "Two.")]
    with pytest.raises(ValueError, match="不一致"):
        claims.validate_checks(replace(draft, checks=points[:1]), complete=True)
