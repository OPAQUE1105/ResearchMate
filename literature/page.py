"""文献导入、按页阅读和证据回查。"""

from dataclasses import replace
from html import escape
from pathlib import Path

import unicodedata

import streamlit as st

from core import database, rehearsal_ui
from review import page as review
from core.navigation import navigate
from core.models import Evidence, Overview, Paper, Task
from literature import reading, reading_ui
from literature import pdf_parser
from literature.evidence import DuplicateEvidenceError, create_evidence, distinct_evidence, resolve_evidence
from literature.library import render_library, save_task


_STYLES = Path(__file__).with_name("workspace.css")
_selection = st.components.v2.component("rm_selection", js=Path(__file__).with_name("selection.js").read_text())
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
        st.session_state[f"{key}:jump"] = selected
        st.session_state[f"{key}:jump-count"] = st.session_state.get(f"{key}:jump-count", 0) + 1


def _open_excerpt(task, item):
    key = f"literature:{task.task_id}"
    if isinstance(item, Overview):
        st.session_state[f"{key}:paper"] = item.paper_id
        st.session_state[f"{key}:tool"] = "整篇大意"
        st.session_state["next_task"] = task.task_id
        st.session_state["workspace_page"] = "文献与审核"
        st.session_state[f"{key}:view"] = _READER
        return
    st.session_state[f"{key}:tool"] = "原句摘录"
    _jump_to_evidence(task, key, item.evidence_id)
    kind, message = st.session_state[f"{key}:notice"]
    if kind == "error":
        st.session_state["excerpt-error"] = message
        st.session_state.pop(f"{key}:notice")
        return
    st.session_state["next_task"] = task.task_id
    st.session_state["workspace_page"] = "文献与审核"
    st.session_state[f"{key}:view"] = _READER


def excerpts(task_id: str) -> None:
    st.html(_STYLES)
    st.title("全部摘录")
    tasks = dict(database.list_tasks())
    left, middle, category = st.columns([1, 1.4, 1.4])
    scope = left.selectbox("任务范围", [None, *tasks], format_func=lambda k: tasks.get(k, "全部任务"))
    kind = category.radio("摘录类型", ["全部", "原句摘录", "整篇大意"], horizontal=True)
    records = []
    titles = {}
    for tid in tasks:
        if scope and scope != tid:
            continue
        task = database.load_task(tid)
        papers = {p.paper_id: p for p in task.papers}
        for item in [*task.overviews, *reversed(distinct_evidence(task.evidence))]:
            if kind != "全部" and (kind == "整篇大意") != isinstance(item, Overview):
                continue
            paper = papers.get(item.paper_id)
            titles[item.paper_id] = paper.title if paper else "来源缺失"
            records.append((task, paper, item))
    source = middle.selectbox("来源论文", [None, *titles], format_func=lambda k: titles.get(k, "全部论文"))
    query, terms = reading_ui.search_box(database.load_task(scope or task_id), "index-search",
                                         placeholder="搜索已保存摘录，例如代码生成的准确性")
    matches = []
    for t, p, e in records:
        if source and source != e.paper_id:
            continue
        content = titles[e.paper_id] + " " + e.text
        score = reading.rank(content, terms) if query else 1
        if score:
            matches.append((score, t, p, e))
    matches.sort(key=lambda row: -row[0])
    matches = [row[1:] for row in matches]
    st.caption(f"{len(matches)} 条摘录 · {len({e.paper_id for _, _, e in matches})} 篇论文")
    if error := st.session_state.pop("excerpt-error", None):
        st.error(error)
    if not matches:
        st.info("没有符合条件的摘录。可调整筛选条件，或从文献库打开 PDF 选取原文。")
    for task, paper, item in matches:
        with st.container(border=True):
            info, action = st.columns([5, 1])
            note = isinstance(item, Overview)
            location = ("整篇大意 · AI 辅助" if item.assisted else "整篇大意") if note else (
                f"第 {item.page} 页" if item.page else "摘要")
            stale = not paper or paper.version != item.paper_version
            info.caption(f"{task.name} · {location}" + (" · 来源已变更" if stale else ""))
            info.text(titles[item.paper_id])
            if note:
                action.button("编辑大意", key=f"note-open:{item.note_id}", disabled=stale,
                              on_click=_open_excerpt, args=(task, item))
            elif item.page:
                action.button("查看原文", key=f"excerpt-open:{task.task_id}:{item.evidence_id}",
                              disabled=stale, on_click=_open_excerpt, args=(task, item))
            st.html(f'<blockquote class="rm-quote">{escape(item.text)}</blockquote>')


def _saved_evidence_panel(task: Task, items: list[Evidence], key: str) -> None:
    papers = {paper.paper_id: paper for paper in task.papers}
    with st.container(key="rm-saved-evidence"):
        st.subheader("已保存证据")
        if not items:
            st.caption("保存的原文会显示在这里。")
        for item in items:
            with st.container(border=True):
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
                    st.button(
                        "回到证据原页", key=f"{key}:open:{item.evidence_id}",
                        on_click=_jump_to_evidence, args=(task, key, item.evidence_id),
                        width="stretch",
                    )


def _reader(task: Task, key: str, preview: bool) -> tuple[Paper, int] | None:
    papers = {paper.paper_id: paper for paper in task.papers if paper.pdf_path}
    if not papers:
        with st.container(border=True, key="rm-reader-empty"):
            st.subheader("证据阅读")
            st.info("从文献库导入一篇 PDF 后，就能在这里逐页阅读并保存原文。")
        return

    if hit := st.session_state.pop(f"{key}:pending-hit", None):
        _jump_to_evidence(task, key, hit)
        st.session_state[f"{key}:tool"] = "原句摘录"
    with st.container(key="rm-reader-toolbar"):
        paper_key = f"{key}:paper"
        last_paper = st.session_state.get(f"{key}:last-paper")
        if paper_key not in st.session_state and last_paper in papers:
            st.session_state[paper_key] = last_paper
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
                page = int(st.number_input(
                    f"跳转到页 · 共 {pages} 页", min_value=1, max_value=pages, step=1,
                    key=page_key,
                ))
                st.session_state[last_page_key] = page
                original = pdf_parser.page_text(document[page - 1])
        except (ValueError, RuntimeError) as error:
            st.error(f"无法显示这篇论文：{error}")
            return

    tool = st.radio("摘录方式", ["原句摘录", "整篇大意", "AI 找原句"], horizontal=True,
                    label_visibility="collapsed", key=f"{key}:tool")
    if tool == "整篇大意":
        reading_ui.overview(task, paper)
        return paper, page
    if tool == "AI 找原句":
        reading_ui.find_sentences(task, paper)
        return paper, page
    _excerpt_form(task, paper, page, original, key, preview)
    _saved_evidence_panel(task, [e for e in distinct_evidence(task.evidence)
                                 if e.paper_id == selected], key)
    if task.evidence:
        st.button("用证据写作", icon=":material/edit_note:", width="stretch",
                  on_click=navigate, args=("AI 写作",))
    return paper, page


def _document(task, key, paper, page):
    target = st.session_state.get(f"{key}:jump")
    item = next((e for e in task.evidence if e.evidence_id == target
                 and e.paper_id == paper.paper_id and e.paper_version == paper.version
                 and e.page == page), None)
    if item:
        review.show_pdf(st, task.task_id, (target, paper, item, st.session_state[f"{key}:jump-count"]))
        return
    review.render_pdf(st, task.task_id, paper, page)


def _match_selection(original: str, selected: str) -> str:
    """Map PDF.js whitespace and ligatures back to an exact source substring."""
    def characters(text):
        for i, char in enumerate(text):
            if not char.isspace():
                for letter in unicodedata.normalize("NFKC", char):
                    yield letter, i

    query = "".join(c for c, _ in characters(selected))
    if not query:
        return selected
    chars = list(characters(original))
    start = "".join(c for c, _ in chars).find(query)
    if start < 0:
        return selected
    return original[chars[start][1]:chars[start + len(query) - 1][1] + 1]


def _excerpt_form(task: Task, paper: Paper, page: int, original: str, key: str, preview: bool) -> None:
    st.caption("在 PDF 中选中一段文字，原文和页码会自动填入。跨页内容请分开摘录。")
    if original.strip():
        with st.expander(f"查看第 {page} 页纯文本"):
            st.code(original, language=None, wrap_lines=True, height=300)
    form_key = f"{key}:excerpt:{paper.paper_id}:{paper.version}:{page}"
    with st.form(form_key, border=False):
        selected_page = st.text_input("摘录所在页", str(page), key=f"{form_key}:source")
        excerpt = st.text_area("选取的原文", height=135, placeholder="在 PDF 中选择文字，或粘贴原文…",
                               key=f"{form_key}:text")
        submitted = st.form_submit_button("保存证据", type="primary", width="stretch")
    if not submitted:
        return
    try:
        if not selected_page.isdecimal() or int(selected_page) < 1:
            raise ValueError("请输入有效的 PDF 页码。")
        page = int(selected_page)
        original = pdf_parser.read_paper_page(paper, page)
        excerpt = _match_selection(original, excerpt)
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
    view_key = f"{key}:view"
    view = st.session_state.setdefault(view_key, _LIBRARY)
    offline = False
    if task.mode == "mock" and view in ("review", "export"):
        with st.sidebar.expander("彩排选项"):
            preference = f"offline-preference:{task_id}"
            offline = st.toggle("使用离线审核与导出", value=st.session_state.get(preference, True),
                                key=f"offline:{task_id}")
            st.session_state[preference] = offline

    def change_view():
        if view == _READER and st.session_state[view_key] == "review":
            paper_id = st.session_state.get(f"{key}:last-paper")
            if paper_id:
                st.session_state[f"{key}:review-focus"] = (
                    paper_id, st.session_state.get(f"{key}:last-page:{paper_id}"),
                    st.session_state.get(f"{key}:jump"),
                )

    def tabs():
        names = {_LIBRARY: "文献库", _READER: "摘录", "review": "审核", "export": "导出"}
        st.segmented_control("文献工作区", list(names), format_func=names.get,
                             required=True, key=view_key, label_visibility="collapsed", on_change=change_view)
        if notice := st.session_state.pop(f"{key}:notice", None):
            kind, message = notice
            (st.error if kind == "error" else st.success)(message)

    if view == _LIBRARY:
        with st.container(key="rm-literature"):
            st.title("文献与审核")
            st.caption(f"{task.name}　·　{len(task.papers)} 篇论文　·　{len(evidence_items)} 条证据")
            tabs()
            render_library(task, key, preview, reader_view=_READER)
        return
    if offline:
        st.session_state.pop(f"{key}:review-focus", None)
    if view == "export" or offline:
        tabs()
        (rehearsal_ui.review if offline else review.render)(task_id)
        return

    with st.container(key="rm-pdf-workspace"):
        st.html(Path(__file__).with_name("reader.html"))
        _selection(key="rm-selection", height=0)
        reader, controls = st.columns([3, 1.25], gap="small")
        with controls, st.container(key="rm-reader-review", border=False):
            tabs()
            if view == _READER:
                selection = _reader(task, key, preview)
            else:
                source = review.render_panel(task_id)
                if source and source[2].page:
                    _, paper, item, _ = source
                    st.session_state[f"{key}:last-paper"] = paper.paper_id
                    st.session_state[f"{key}:last-page:{paper.paper_id}"] = item.page
                    st.session_state[f"{key}:jump"] = item.evidence_id
                    st.session_state[f"{key}:jump-count"] = source[3]
        with reader, st.container(key="rm-reader-document"):
            if view == "review" and source:
                review.show_pdf(st, task_id, source)
            elif view == _READER and selection:
                _document(task, key, *selection)
            else:
                st.info("在文献库中打开论文，或切换到「摘录」阅读原文。")
