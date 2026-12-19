"""文献导入、按页阅读和证据回查。"""

from dataclasses import replace
from html import escape
from pathlib import Path

import pymupdf
import streamlit as st

from core import database
from core.models import Evidence, Paper, Task
from literature import pdf_parser
from literature.evidence import DuplicateEvidenceError, create_evidence, distinct_evidence, resolve_evidence
from literature.library import render_library, save_task


_STYLES = Path(__file__).with_name("workspace.css")
_LIBRARY = "文献库"
_READER = "证据阅读"


def _jump_to_evidence(task: Task, key: str, selected: str) -> None:
    try:
        paper, item = resolve_evidence(task, selected)
    except (KeyError, ValueError) as error:
        st.session_state[f"{key}:notice"] = ("error", f"证据暂时无法回查：{error}")
    else:
        st.session_state[f"{key}:paper"] = paper.paper_id
        st.session_state[f"{key}:page:{paper.paper_id}"] = item.page
        st.session_state[f"{key}:notice"] = ("success", f"已定位到 PDF 第 {item.page} 页")
        st.session_state[f"{key}:reveal-reader"] = True


def _saved_evidence_panel(task: Task, items: list[Evidence], key: str) -> None:
    papers = {paper.paper_id: paper for paper in task.papers}
    with st.container(border=True, key="rm-saved-evidence"):
        st.subheader("已保存证据")
        if not items:
            st.caption("保存的原文会显示在这里。")
        for item in items:
            with st.container(border=True):
                text_column, action_column = st.columns([5, 1.18], vertical_alignment="center")
                with text_column:
                    paper = papers.get(item.paper_id)
                    title = paper.title if paper else "来源缺失"
                    location = "摘要" if item.page is None else f"PDF 第 {item.page} 页"
                    version = f"v{item.paper_version}"
                    if paper and paper.version != item.paper_version:
                        version += " · 旧版证据"
                    st.html(f"""
                        <div class="rm-evidence-source">
                          <strong>{escape(title)}</strong>
                          <span>{escape(f'{location} · {version}')}</span>
                        </div>
                        <blockquote class="rm-quote">{escape(item.text)}</blockquote>
                        """)
                if item.page is not None:
                    with action_column:
                        st.button(
                            "回到证据原页", key=f"{key}:open:{item.evidence_id}",
                            on_click=_jump_to_evidence, args=(task, key, item.evidence_id),
                            width="stretch",
                        )


def _reader(task: Task, key: str, preview: bool) -> None:
    papers = {paper.paper_id: paper for paper in task.papers if paper.pdf_path}
    if not papers:
        with st.container(border=True, key="rm-reader-empty"):
            st.subheader("证据阅读")
            st.info("从文献库导入一篇 PDF 后，就能在这里逐页阅读并保存原文。")
        return

    with st.container(border=True, key="rm-reader-toolbar"):
        paper_key = f"{key}:paper"
        last_paper = st.session_state.get(f"{key}:last-paper")
        if paper_key not in st.session_state and last_paper in papers:
            st.session_state[paper_key] = last_paper
        source_column, page_column = st.columns([4, 1], gap="medium", vertical_alignment="center")
        with source_column:
            selected = st.selectbox(
                "阅读论文", list(papers), format_func=lambda paper_id: papers[paper_id].title,
                key=paper_key,
            )
        st.session_state[f"{key}:last-paper"] = selected
        paper = papers[selected]
        try:
            with pdf_parser.open_paper_pdf(paper) as document:
                pages = len(document)
                page_key = f"{key}:page:{paper.paper_id}"
                last_page_key = f"{key}:last-page:{paper.paper_id}"
                if page_key not in st.session_state and last_page_key in st.session_state:
                    st.session_state[page_key] = min(st.session_state[last_page_key], pages)
                with page_column:
                    page = int(st.number_input(
                        "PDF 页码", min_value=1, max_value=pages, step=1,
                        key=page_key,
                    ))
                st.session_state[last_page_key] = page
                pdf_page = document[page - 1]
                original = pdf_parser.page_text(pdf_page)
                scale = min(2.0, 1400 / max(pdf_page.rect.width, pdf_page.rect.height, 1))
                image = pdf_page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                preview_image = image.tobytes("png")
        except (ValueError, RuntimeError) as error:
            st.error(f"无法显示这篇论文：{error}")
            return

    with st.container(key="rm-reader-grid"):
        preview_column, excerpt_column = st.columns([1.12, 1], gap="medium", border=True)
        with preview_column:
            st.subheader("PDF 原页")
            st.caption(f"第 {page} / {pages} 页 · 来源版本 v{paper.version}")
            with st.container(height=610, border=True, key="rm-page-frame"):
                st.image(preview_image, width="stretch")
        with excerpt_column:
            _excerpt_form(task, paper, page, original, key, preview)


def _excerpt_form(task: Task, paper: Paper, page: int, original: str, key: str, preview: bool) -> None:
    st.subheader("原文与摘录")
    if not original.strip():
        st.info("这一页没有可提取的文本，请换一页阅读。")
        return
    st.caption("本页原文")
    st.code(original, language=None, wrap_lines=True, height=300)
    with st.form(f"{key}:excerpt:{paper.paper_id}:{page}", border=False):
        excerpt = st.text_area("选取的原文", height=200, placeholder="从上方复制要保存的句子或段落")
        submitted = st.form_submit_button("保存证据", type="primary", width="stretch")
    if not submitted:
        return
    try:
        item = create_evidence(task, paper.paper_id, page, excerpt)
        save_task(replace(task, evidence=[*task.evidence, item]), preview)
    except DuplicateEvidenceError as error:
        st.info(str(error))
    except (KeyError, ValueError, RuntimeError) as error:
        st.error(f"无法保存证据：{error}")
    else:
        st.session_state[f"{key}:notice"] = ("success", f"已保存证据，来源为 PDF 第 {page} 页。")
        st.rerun()


def render(task_id: str) -> None:
    key = f"literature:{task_id}"
    preview = False
    try:
        task = database.load_task(task_id)
    except NotImplementedError:
        preview = True
        task = st.session_state.setdefault(
            f"literature:task:{task_id}", Task(task_id, "课堂综述")
        )
    except (KeyError, RuntimeError) as error:
        st.error(f"无法读取当前任务：{error}")
        return

    st.html(_STYLES)
    evidence_items = distinct_evidence(task.evidence)
    if preview:
        st.sidebar.caption("会话预览 · 本次会话保存")
    with st.container(key="rm-literature"):
        st.html(f"""
            <header class="rm-workspace-header">
              <div>
                <h1>文献与证据</h1>
                <p>{escape(task.name)}</p>
              </div>
              <div class="rm-workspace-counts">
                <span><strong>{len(task.papers)}</strong> 篇论文</span>
                <span><strong>{len(evidence_items)}</strong> 条证据</span>
              </div>
            </header>
            """)
        view_key = f"{key}:view"
        st.session_state.setdefault(view_key, _LIBRARY)
        view = st.segmented_control(
            "文献工作区", [_LIBRARY, _READER], required=True, key=view_key,
            label_visibility="collapsed",
        )
        notice = st.session_state.pop(f"{key}:notice", None)
        if notice:
            kind, message = notice
            (st.error if kind == "error" else st.success)(message)
        if view == _READER:
            _reader(task, key, preview)
            _saved_evidence_panel(task, evidence_items, key)
            if st.session_state.pop(f"{key}:reveal-reader", False):
                st.html("""
                    <script>
                      requestAnimationFrame(() => {
                        document.querySelector('.st-key-rm-reader-toolbar')?.scrollIntoView();
                      });
                    </script>
                    """, unsafe_allow_javascript=True)
        else:
            render_library(task, key, preview, reader_view=_READER)
