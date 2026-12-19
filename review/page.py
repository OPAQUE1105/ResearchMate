"""审核工作区。所有用户操作通过共享数据库保存。"""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from core import database as db
from literature.evidence import resolve_evidence
from review import approval
from review.exporter import export_docx


def render(task_id: str) -> None:
    import streamlit as st

    task = db.load_task(task_id)
    refreshed = approval.invalidate_stale(task)
    if refreshed != task:
        task = db.save_task(refreshed)
        st.warning("部分审批已失效，请重新核对来源。")
    st.header("审核与导出")
    valid = {}
    for item in task.evidence:
        try:
            paper, evidence = resolve_evidence(task, item.evidence_id)
            location = f"第 {evidence.page} 页" if evidence.page else "摘要"
            valid[item.evidence_id] = f"{paper.title} · {location} · {evidence.text[:80]}"
        except (KeyError, ValueError, OSError):
            pass
    with st.expander("新增人工观点"):
        with st.form(f"manual:{task_id}"):
            claim = st.text_area("观点")
            refs = st.multiselect("关联证据", list(valid), format_func=valid.get)
            if st.form_submit_button("保存待审核观点"):
                draft = approval.create_manual_draft(task, claim, tuple(refs))
                db.save_task(replace(task, drafts=[*task.drafts, draft]))
                st.rerun()
    for draft in task.drafts:
        key = f"{draft.draft_id}:{draft.version}"
        with st.expander(f"{draft.kind} · {draft.status} · {draft.claim[:55]}", expanded=True):
            for ref in draft.evidence_ids:
                try:
                    paper, item = resolve_evidence(task, ref)
                    location = f"PDF 第 {item.page} 页" if item.page else "摘要"
                    st.caption(f"{paper.title} · {location}")
                    st.write(item.text)
                    if paper.pdf_path:
                        st.download_button("打开来源 PDF", db.source_path(paper.pdf_path).read_bytes(),
                                           file_name=f"{paper.paper_id}.pdf", key=f"{key}:{ref}")
                except (KeyError, ValueError, OSError):
                    st.warning("证据不可用，请重新选择当前版本。")
            with st.form(f"edit:{key}"):
                text = st.text_area("观点正文", draft.claim)
                refs = st.multiselect("关联证据", list(valid),
                                      default=[r for r in draft.evidence_ids if r in valid],
                                      format_func=valid.get)
                if st.form_submit_button("保存修改"):
                    db.save_task(approval.edit_draft(task, draft.draft_id, text, tuple(refs)))
                    st.rerun()
            st.caption("批准针对当前已保存内容；修改后请先保存。")
            left, right = st.columns(2)
            if left.button("批准当前版本", key=f"approve:{key}", disabled=not set(draft.evidence_ids) <= valid.keys()):
                db.save_task(approval.review_draft(task, draft.draft_id, approve=True))
                st.rerun()
            if right.button("拒绝观点", key=f"reject:{key}"):
                db.save_task(approval.review_draft(task, draft.draft_id, approve=False))
                st.rerun()
    st.subheader("最终导出")
    if st.button("批准当前综述并允许导出", disabled=not approval.body(task) or any(
            d.status != "approved" for d in approval.body(task))):
        db.save_task(approval.approve_export(task))
        st.rerun()
    if approval.can_export(task):
        with TemporaryDirectory() as folder:
            path = export_docx(task_id, Path(folder) / "ResearchMate.docx")
            st.download_button("下载 Word", path.read_bytes(), "ResearchMate.docx",
                               mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                               on_click="ignore")
    else:
        st.info("请逐条审批纳入正文的观点，再批准最终导出。")
