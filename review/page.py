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
from review.exporter import export_docx, export_draft_docx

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


def _confirm_draft_download(task_id, shown):
    """A download confirms only the exact saved draft shown by the download button."""
    def apply(latest):
        current = next((d for d in latest.drafts if d.draft_id == shown.draft_id), None)
        if current != shown:
            raise PermissionError("草稿已变更，请重新打开当前版本。")
        return approval.review_draft(latest, shown.draft_id, approve=True)
    db.update_task(task_id, apply)


def _draft_editor(st, task, draft, sources, labels) -> None:
    key = f"review-edit:{draft.draft_id}:{draft.version}"
    text = st.text_area("观点正文", draft.claim, height=160, key=key + ":text")
    english = st.text_area("English", draft.english, height=160, key=key + ":en") if draft.english else ""
    refs = tuple(st.multiselect("关联证据", list(labels),
                               default=[ref for ref in draft.evidence_ids if ref in labels],
                               format_func=labels.get, key=key + ":refs"))
    dirty = (text.strip(), refs, english.strip()) != (draft.claim, draft.evidence_ids, draft.english)
    stale = not draft.evidence_ids or any(ref not in sources for ref in draft.evidence_ids)

    def confirmed():
        try:
            _confirm_draft_download(task.task_id, draft)
        except (ValueError, KeyError, OSError, RuntimeError, PermissionError) as error:
            st.session_state[key + ":notice"] = str(error)

    if message := st.session_state.pop(key + ":notice", None):
        st.warning(message)
    data = b""
    if dirty:
        st.warning("还有未保存的修改。请先保存，再导出这段的新版本。")
    elif not stale:
        try:
            data = export_draft_docx(task.task_id, draft.draft_id, draft.version)
        except (ValueError, KeyError, OSError, RuntimeError, PermissionError) as error:
            st.warning(f"暂时无法导出：{error}")
    st.download_button("导出当前版本", data, f"ResearchMate-{draft.draft_id[:8]}-v{draft.version}.docx",
                       mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                       type="primary", width="stretch", disabled=not data, on_click=confirmed,
                       key=key + ":download",
                       help="下载当前这段，并标记它已确认；不会确认或导出其他观点。")
    save, reject = st.columns(2)
    if save.button("保存修改", key=key + ":save", disabled=not dirty):
        try:
            updated = approval.edit_draft(task, draft.draft_id, text, refs)
            if english.strip() != draft.english:
                if not english.strip():
                    raise ValueError("请保留英文段落。")
                current = next(d for d in updated.drafts if d.draft_id == draft.draft_id)
                replacement = replace(current, english=english.strip(), version=max(current.version, draft.version + 1),
                                      status="pending")
                updated = replace(updated, drafts=[replacement if d.draft_id == draft.draft_id else d for d in updated.drafts],
                                  approvals=[a for a in updated.approvals if a.draft_id not in (None, draft.draft_id)])
            if updated != task:
                db.save_task(updated)
                st.rerun()
        except (ValueError, OSError, RuntimeError) as error:
            st.warning(str(error))
    if reject.button("拒绝观点", key=key + ":reject", disabled=dirty):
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


def render_panel(task_id: str, *, exporting=False):

    task = db.load_task(task_id)
    refreshed = approval.invalidate_stale(task)
    if refreshed != task:
        task = db.save_task(refreshed)
        st.warning("部分审批已失效，请重新核对来源。")
    if exporting:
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
        st.info("还没有草稿。请先在写作页保存一段观点。")
        st.button("开始写作", on_click=navigate, args=("写作",))
    return source


def render(task_id: str) -> None:
    """Standalone entry point for callers outside the integrated reader."""
    source = render_panel(task_id)
    if source:
        show_pdf(st, task_id, source)
