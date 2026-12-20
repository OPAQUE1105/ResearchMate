"""逐条对照证据审核观点，并确认当前导出范围。"""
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
from review import approval, trace
from review.exporter import export_bib, export_docx, export_draft_bib, export_draft_docx

_STATUS = {"pending": "待确认", "approved": "已确认", "rejected": "不采用"}


def _rect_marks(page, text):
    excerpt = " ".join(text.split())
    rectangles = page.search_for(excerpt)
    if not rectangles:
        rectangles = page.search_for(excerpt, flags=pymupdf.TEXTFLAGS_SEARCH & ~pymupdf.TEXT_DEHYPHENATE)
    if not rectangles and "- " in excerpt:
        rectangles = page.search_for(excerpt.replace("- ", ""))
    marks = []
    for rectangle in rectangles:
        bounds = rectangle * page.rotation_matrix
        marks.append([bounds.x0 / page.rect.width, bounds.y0 / page.rect.height,
                      bounds.width / page.rect.width, bounds.height / page.rect.height])
    return marks


def pdf_viewer_key(task_id, paper):
    return f"paper:{task_id}:{paper.paper_id}:{paper.version}"


def render_pdf(st, task_id, paper, page_number, *, item=None, jump=0, annotations=()):
    """Keep one PDF viewer per source version, with separate citation highlights and underlines."""
    try:
        with open_paper_pdf(paper) as document:
            page = document[page_number - 1]
            marks = _rect_marks(page, item.text) if item else []
            underlines = []
            for note in annotations:
                if (note.paper_id == paper.paper_id and note.paper_version == paper.version
                        and 1 <= note.page <= len(document)):
                    rects = _rect_marks(document[note.page - 1], note.text)
                    if rects:
                        underlines.append({"id": note.annotation_id, "page": note.page, "marks": rects})
            pdf = document.tobytes(no_new_id=True)
    except (ValueError, IndexError):
        st.warning("原文无法读取，请在文献库中核对 PDF。")
        return

    if item and not marks:
        st.caption(f"已定位到第 {page_number} 页，可在「查看摘录」中对照。")
    viewer_key = pdf_viewer_key(task_id, paper)
    target = {"id": [viewer_key, page_number, item.evidence_id if item else None, jump],
              "page": page_number, "marks": marks, "underlines": underlines}
    st.html(f'<span hidden data-rm-pdf-target="{escape(json.dumps(target), quote=True)}"></span>')
    pdf_viewer(pdf, height=820, render_text=True, pages_vertical_spacing=14,
               key=viewer_key)


def show_pdf(st, task_id, source, *, annotations=()) -> None:
    if source is None:
        st.info("为当前观点关联证据后，可在这里查看原文。")
        return
    selected, paper, item, jump = source
    if item.page is None:
        st.subheader(paper.title)
        st.caption("摘要证据")
        st.write(item.text)
        return
    render_pdf(st, task_id, paper, item.page, item=item, jump=jump, annotations=annotations)


def draft_download(st, task, draft, *, disabled=False, key):
    data = bib = b""
    if not disabled:
        try:
            data = export_draft_docx(task.task_id, draft.draft_id, draft.version)
            bib = export_draft_bib(task.task_id, draft.draft_id, draft.version)
        except (ValueError, KeyError, OSError, RuntimeError, PermissionError) as error:
            st.warning(f"暂时无法下载：{error}")
    prefix = "单段" if draft.status == "approved" else "未审核草稿"
    st.caption(f"{prefix} · 仅包含本段已保存的版本及其证据，整篇导出须另行确认。")
    st.download_button("下载本段 Word", data, f"ResearchMate-{prefix}-{draft.draft_id[:8]}-v{draft.version}.docx",
                       mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                       width="stretch", disabled=not data, on_click="ignore",
                       key=key + ":download",
                       help="只下载当前已保存段落，不会确认它，也不会改变其他段落的状态。")
    st.download_button("下载本段参考文献 .bib", bib,
                       f"ResearchMate-{draft.draft_id[:8]}-v{draft.version}.bib",
                       mime="application/x-bibtex", width="stretch", disabled=not bib,
                       on_click="ignore", key=key + ":download-bib",
                       help="仅包含该段实际引用的文献；引用键和 Word 中一致。")
    if bib:
        with st.expander("查看本段 BibTeX 代码"):
            st.code(bib.decode("utf-8"), language="latex")




def _continue_current(task, draft_id):
    navigate("写作")
    key = f"writing:{task.task_id}"
    st.session_state[key + ":active-draft"] = draft_id
    st.session_state.pop(key + ":draft-choice", None)
    selected = next(d.evidence_ids for d in task.drafts if d.draft_id == draft_id)
    st.session_state[key + ":selected"] = list(selected)


def _export_panel(st, task) -> None:
    st.title("导出 Word")
    st.caption(f"{task.name} · 仅导出已确认的正文段落，独立阅读摘要和不采用的段落不计入。")
    included = approval.body(task)
    if not included:
        st.info("先保存一段正文，再来确认导出。")
        return
    pending = sum(draft.status != "approved" for draft in included)
    with st.expander(f"查看本次正文 · {len(included)} 条正文段落", expanded=True):
        if pending:
            for number, draft in enumerate(included, 1):
                st.caption(f"P{number:02d} · {_STATUS[draft.status]} · 版本 {draft.version}")
                st.text(draft.claim)
                if draft.english:
                    st.text(draft.english)
        else:
            try:
                trace.preview(st, trace.build(task, included))
            except (ValueError, KeyError, OSError) as error:
                st.warning(f"证据已变更，请返回写作页核对。{error}")
                return
    if pending:
        st.info(f"还有 {pending} 段没有确认。可以回到该段落核对证据、确认后再导出整篇。")
        first = next(d for d in included if d.status != "approved")
        st.button("回到待确认段落", type="primary", on_click=_continue_current, args=(task, first.draft_id))
        return
    if not approval.can_export(task):
        if st.button("确认本次正文", type="primary", key=f"export:{task.task_id}:{task.revision}"):
            db.save_task(approval.approve_export(task))
            st.rerun()
        return
    st.success("当前正文版本已批准，可以导出。")
    with TemporaryDirectory() as folder:
        path = export_docx(task.task_id, Path(folder) / "ResearchMate.docx")
        st.download_button("下载 Word", path.read_bytes(), "ResearchMate.docx",
                           mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                           on_click="ignore", type="primary")
        try:
            bib = export_bib(task.task_id)
        except (ValueError, KeyError, OSError, RuntimeError, PermissionError) as error:
            st.warning(f"暂时无法下载参考文献：{error}")
        else:
            st.download_button("下载整篇参考文献 .bib", bib, "ResearchMate.bib",
                               mime="application/x-bibtex", disabled=not bib,
                               on_click="ignore", key="export:download-bib")
            if bib:
                with st.expander("查看整篇 BibTeX 代码"):
                    st.code(bib.decode("utf-8"), language="latex")




def render(task_id: str) -> None:
    """Full-document export only; individual review happens on each writing draft."""
    task = db.load_task(task_id)
    refreshed = approval.invalidate_stale(task)
    if refreshed != task:
        task = db.save_task(refreshed)
        st.warning("部分确认已失效，请重新核对来源。")
    _export_panel(st, task)
