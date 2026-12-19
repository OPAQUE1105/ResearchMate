"""逐条对照证据审核观点，并确认当前导出范围。"""
from dataclasses import replace
from html import escape
import json
from pathlib import Path

import pymupdf
import streamlit as st
from tempfile import TemporaryDirectory

from streamlit_pdf_viewer import pdf_viewer

from core import database as db
from core.navigation import navigate
from literature.evidence import resolve_evidence
from literature.pdf_parser import open_paper_pdf
from review import approval
from review.exporter import export_docx

_STATUS = {"pending": "待审", "approved": "已批准", "rejected": "已拒绝"}
_KIND = {"summary": "摘要", "synthesis": "综述"}



def _select_evidence(st, draft, sources):
    refs = [ref for ref in draft.evidence_ids if ref in sources]
    if len(refs) != len(draft.evidence_ids):
        st.warning("部分证据已失效。请重新关联当前版本的证据。")
    if not refs:
        return None

    key = f"review-pdf:{draft.draft_id}:{draft.version}"
    numbers = {ref: number for number, ref in enumerate(draft.evidence_ids, 1)}

    def evidence_label(ref):
        paper, item = sources[ref]
        location = f"第 {item.page} 页" if item.page else "摘要"
        return f"证据 {numbers[ref]} · {location} · {paper.title}"

    selected = st.selectbox("定位关联证据", refs, format_func=evidence_label, key=f"{key}:source")
    paper, item = sources[selected]
    st.caption(f"{paper.title} · 第 {item.page} 页" if item.page else paper.title)
    with st.expander("查看摘录", expanded=item.page is None):
        st.write(item.text)
    jump_key = f"{key}:jump"
    if item.page is not None and st.button("回到证据位置", key=f"{key}:return"):
        st.session_state[jump_key] = st.session_state.get(jump_key, 0) + 1
    return selected, paper, item, st.session_state.get(jump_key, 0)


def render_pdf(st, task_id, paper, page_number, *, item=None, jump=0):
    """Keep one viewer per source version. Navigation and highlights are handled in the browser."""
    try:
        with open_paper_pdf(paper) as document:
            page = document[page_number - 1]
            marks = []
            if item:
                excerpt = " ".join(item.text.split())
                rectangles = page.search_for(excerpt)
                if not rectangles:
                    rectangles = page.search_for(
                        excerpt, flags=pymupdf.TEXTFLAGS_SEARCH & ~pymupdf.TEXT_DEHYPHENATE
                    )
                if not rectangles and "- " in excerpt:
                    rectangles = page.search_for(excerpt.replace("- ", ""))
                for rectangle in rectangles:
                    bounds = rectangle * page.rotation_matrix
                    marks.append([bounds.x0 / page.rect.width, bounds.y0 / page.rect.height,
                                  bounds.width / page.rect.width, bounds.height / page.rect.height])
            pdf = document.tobytes(no_new_id=True)
    except (ValueError, IndexError):
        st.warning("原文无法读取，请在文献库中核对 PDF。")
        return

    if item and not marks:
        st.caption(f"已定位到第 {page_number} 页，可在「查看摘录」中对照。")
    viewer_key = f"paper:{task_id}:{paper.paper_id}:{paper.version}"
    target = {"id": [viewer_key, page_number, item.evidence_id if item else None, jump],
              "page": page_number, "marks": marks}
    st.html(f'<span hidden data-rm-pdf-target="{escape(json.dumps(target), quote=True)}"></span>')
    pdf_viewer(pdf, height=820, render_text=True, pages_vertical_spacing=14,
               key=viewer_key)


def show_pdf(st, task_id, source) -> None:
    if source is None:
        st.info("为当前观点关联证据后，可在这里查看原文。")
        return
    selected, paper, item, jump = source
    if item.page is None:
        st.subheader(paper.title)
        st.caption("摘要证据")
        st.write(item.text)
        return
    render_pdf(st, task_id, paper, item.page, item=item, jump=jump)


def _draft_editor(st, task, draft, sources, labels) -> None:
    key = f"{draft.draft_id}:{draft.version}"
    with st.form(f"edit:{key}", enter_to_submit=False, border=False):
        text = st.text_area("观点正文", draft.claim, height=160)
        english = st.text_area("English", draft.english, height=160) if draft.english else ""
        refs = tuple(st.multiselect("关联证据", list(labels),
                                   default=[ref for ref in draft.evidence_ids if ref in labels],
                                   format_func=labels.get))
        accept = st.form_submit_button("批准当前版本", type="primary", width="stretch",
                                       disabled=any(ref not in sources for ref in draft.evidence_ids))
        save, reject = st.columns(2)
        if save.form_submit_button("保存修改"):
            updated = approval.edit_draft(task, draft.draft_id, text, refs)
            if english.strip() != draft.english:
                if not english.strip():
                    st.warning("请保留英文段落。")
                    return
                current = next(d for d in updated.drafts if d.draft_id == draft.draft_id)
                replacement = replace(current, english=english.strip(), version=max(current.version, draft.version + 1),
                                      status="pending")
                updated = replace(updated, drafts=[replacement if d.draft_id == draft.draft_id else d for d in updated.drafts],
                                  approvals=[a for a in updated.approvals if a.draft_id not in (None, draft.draft_id)])
            if updated != task:
                db.save_task(updated)
                st.rerun()
            st.info("没有需要保存的修改。")
        if accept:
            if (text.strip(), refs, english.strip()) != (draft.claim, draft.evidence_ids, draft.english):
                st.warning("还有未保存的修改。先保存，再批准新版本。")
            else:
                db.save_task(approval.review_draft(task, draft.draft_id, approve=True))
                st.rerun()
        if reject.form_submit_button("拒绝观点"):
            db.save_task(approval.review_draft(task, draft.draft_id, approve=False))
            st.rerun()


def _export_panel(st, task) -> None:
    st.title("导出 Word")
    st.caption(f"{task.name} · 仅导出已批准的综述，摘要和已拒绝观点不计入正文。")
    included = approval.body(task)
    if not included:
        st.info("添加一条综述观点后，即可开始审批。")
        return
    pending = sum(draft.status != "approved" for draft in included)
    with st.expander(f"查看本次正文 · {len(included)} 条综述观点", expanded=True):
        for number, draft in enumerate(included, 1):
            st.caption(f"观点 {number} · {_STATUS[draft.status]} · 版本 {draft.version}")
            st.write(draft.claim)
    if pending:
        st.info(f"还有 {pending} 条正文观点待审。全部批准后可确认导出。")
        st.button("继续审核", type="primary", on_click=navigate, args=("review",))
        return
    if not approval.can_export(task):
        if st.button("批准当前综述并允许导出", type="primary"):
            db.save_task(approval.approve_export(task))
            st.rerun()
        return
    st.success("当前正文版本已批准，可以导出。")
    with TemporaryDirectory() as folder:
        path = export_docx(task.task_id, Path(folder) / "ResearchMate.docx")
        st.download_button("下载 Word", path.read_bytes(), "ResearchMate.docx",
                           mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                           on_click="ignore", type="primary")


def _focus_review(task, sources):
    """When switching from reading, prefer the cited page, then the same paper."""
    focus = st.session_state.pop(f"literature:{task.task_id}:review-focus", None)
    if not focus:
        return
    paper_id, page, last_ref = focus
    choices = []
    for draft in task.drafts:
        for ref in draft.evidence_ids:
            if ref not in sources or sources[ref][0].paper_id != paper_id:
                continue
            same_page = sources[ref][1].page == page
            rank = (same_page and ref == last_ref, same_page, draft.status == "pending")
            choices.append((rank, draft, ref))
    if not choices:
        st.info("当前论文还没有被观点引用。下方列出任务中的其他观点。")
        return
    _, draft, ref = max(choices, key=lambda entry: entry[0])
    st.session_state[f"review-draft:{task.task_id}"] = draft.draft_id
    st.session_state[f"review-pdf:{draft.draft_id}:{draft.version}:source"] = ref


def render_panel(task_id: str):

    task = db.load_task(task_id)
    refreshed = approval.invalidate_stale(task)
    if refreshed != task:
        task = db.save_task(refreshed)
        st.warning("部分审批已失效，请重新核对来源。")
    if st.session_state.get(f"literature:{task_id}:view") == "export":
        _export_panel(st, task)
        return

    source = None
    sources = {}
    labels = {}
    for item in task.evidence:
        try:
            paper, evidence = resolve_evidence(task, item.evidence_id)
        except (KeyError, ValueError, OSError):
            continue
        location = f"第 {evidence.page} 页" if evidence.page else "摘要"
        sources[item.evidence_id] = paper, evidence
        labels[item.evidence_id] = f"{paper.title} · {location} · {evidence.text[:80]}"

    if task.drafts:
        _focus_review(task, sources)
        drafts = {draft.draft_id: draft for draft in task.drafts}
        first_pending = next((i for i, d in enumerate(task.drafts) if d.status == "pending"), 0)
        selected = st.selectbox(
            "当前观点", list(drafts), index=first_pending, key=f"review-draft:{task_id}",
            format_func=lambda ref: f"{_STATUS[drafts[ref].status]} · "
                                    f"{_KIND[drafts[ref].kind]} · {drafts[ref].claim[:50]}",
        )
        draft = drafts[selected]
        st.caption(f"{_STATUS[draft.status]} · 版本 {draft.version}")
        source = _select_evidence(st, draft, sources)
        _draft_editor(st, task, draft, sources, labels)
    else:
        st.session_state.pop(f"literature:{task_id}:review-focus", None)
        st.info("还没有草稿。可以先写作，或在下方添加人工观点。")
        st.button("开始写作", on_click=navigate, args=("AI 写作",))

    with st.expander("新增人工观点"):
        with st.form(f"manual:{task_id}"):
            claim = st.text_area("观点")
            refs = st.multiselect("关联证据", list(labels), format_func=labels.get)
            if st.form_submit_button("保存待审核观点"):
                draft = approval.create_manual_draft(task, claim, tuple(refs))
                db.save_task(replace(task, drafts=[*task.drafts, draft]))
                st.rerun()
    return source


def render(task_id: str) -> None:
    """Standalone entry point for callers outside the integrated reader."""
    source = render_panel(task_id)
    if source:
        show_pdf(st, task_id, source)
