"""文献导入、按页阅读和证据回查。"""

from dataclasses import replace
from html import escape
from pathlib import Path

import unicodedata

import streamlit as st

from core import database
from review import page as review
from core.navigation import navigate
from core.models import Evidence, Overview, Paper, Task
from literature import annotations, reading, reading_ui, notes_ui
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
        st.session_state["workspace_page"] = "文献与摘录"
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
    st.session_state["workspace_page"] = "文献与摘录"
    st.session_state[f"{key}:view"] = _READER



def open_annotation(task, mark):
    key = f"literature:{task.task_id}"
    _jump_annotation(key, mark)
    st.session_state[f"{key}:tool"] = "原句摘录"
    st.session_state["next_task"] = task.task_id
    st.session_state["workspace_page"] = "文献与摘录"
    st.session_state[f"{key}:view"] = _READER


def annotation_search_results(task, matches, *, surface, grouped=True):
    if not matches:
        return
    if grouped:
        st.markdown("**匹配的阅读批注**")
    for paper, mark in matches:
        with st.container(border=True):
            st.caption(f"{paper.title} · 第 {mark.page} 页 · 阅读批注")
            st.text(mark.text)
            if mark.note:
                st.text(mark.note)
            st.button("查看批注", key=f"{surface}:annotation-open:{task.task_id}:{mark.annotation_id}",
                      on_click=open_annotation, args=(task, mark))


def excerpts(task_id: str) -> None:
    st.html(_STYLES)
    st.title("摘录库")
    tasks = dict(database.list_tasks())
    left, middle, category = st.columns([1, 1.4, 1.4])
    scope = left.selectbox("任务范围", [None, *tasks], format_func=lambda k: tasks.get(k, "全部任务"))
    kind = category.radio("摘录类型", ["全部", "原句摘录", "整篇大意", "阅读批注"], horizontal=True)
    records = []
    titles = {}
    notes = database.evidence_notes(scope)
    annotation_notes = {}
    annotation_records = []
    for tid in tasks:
        if scope and scope != tid:
            continue
        task = database.load_task(tid)
        papers = {p.paper_id: p for p in task.papers}
        linked, standalone = annotations.search_index(task)
        annotation_notes.update({(tid, ref): note for ref, note in linked.items()})
        if kind in ("全部", "阅读批注"):
            for mark in standalone:
                paper = papers[mark.paper_id]
                titles[mark.paper_id] = paper.title
                annotation_records.append((task, paper, mark))
        for item in [*task.overviews, *reversed(distinct_evidence(task.evidence))]:
            if kind != "全部" and (kind == "整篇大意") != isinstance(item, Overview):
                continue
            paper = papers.get(item.paper_id)
            titles[item.paper_id] = paper.title if paper else "来源缺失"
            records.append((task, paper, item))
    source = middle.selectbox("来源论文", [None, *titles], format_func=lambda k: titles.get(k, "全部论文"))
    query, terms = reading_ui.search_box(database.load_task(scope or task_id), "index-search",
                                         placeholder="搜索论文、摘录或我的备注")
    matches = []
    for t, p, e in records:
        if source and source != e.paper_id:
            continue
        content = titles[e.paper_id] + " " + e.text
        user_note = notes.get((t.task_id, getattr(e, "evidence_id", "")), "")
        annotation_note = annotation_notes.get((t.task_id, getattr(e, "evidence_id", "")), "")
        score = reading.rank(content + " " + user_note + " " + annotation_note, terms) if query else 1
        if score:
            matches.append((score, t, p, e))
    matches.sort(key=lambda row: -row[0])
    matches = [row[1:] for row in matches]
    st.caption(f"{len(matches)} 条摘录 · {len({e.paper_id for _, _, e in matches})} 篇论文")
    if error := st.session_state.pop("excerpt-error", None):
        st.error(error)
    annotation_matches = [(t, p, a) for t, p, a in annotation_records
                          if (not source or source == p.paper_id)
                          and (not query or reading.rank(" ".join((p.title, a.text, a.note)), terms))]
    if not matches and not annotation_matches:
        st.info("没有符合条件的摘录或批注。可调整筛选条件，或从文献库打开 PDF。")
    if annotation_matches:
        st.markdown(f"**阅读批注（{len(annotation_matches)} 条）**")
        for t, p, mark in annotation_matches:
            annotation_search_results(t, [(p, mark)], surface="index", grouped=False)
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
            if not note:
                notes_ui.editor(task.task_id, item.evidence_id, notes, surface="index")


def _saved_evidence_panel(task: Task, items: list[Evidence], key: str, paper: Paper, page: int) -> None:
    valid_here = [e for e in items if e.page == page and e.paper_version == paper.version]
    target = st.session_state.get(f"{key}:jump")
    current = next((e for e in valid_here if e.evidence_id == target),
                   valid_here[-1] if valid_here else None)
    others = [e for e in items if e != current]
    notes = database.evidence_notes(task.task_id)

    def card(item):
        with st.container(border=True):
            location = "摘要" if item.page is None else f"PDF 第 {item.page} 页"
            stale = item.paper_version != paper.version
            st.caption(location + (" · 旧版证据" if stale else ""))
            st.text(item.text)
            if item.page is not None:
                st.button("回到证据原页", key=f"{key}:open:{item.evidence_id}",
                          on_click=_jump_to_evidence, args=(task, key, item.evidence_id),
                          width="stretch", disabled=stale)
            notes_ui.editor(task.task_id, item.evidence_id, notes, surface="reader")

    with st.container(key="rm-saved-evidence"):
        st.subheader("当前证据")
        if current:
            card(current)
        else:
            st.caption("当前页没有已保存的原文摘录。")
        if others:
            with st.expander(f"其他证据（{len(others)} 条）", expanded=False):
                for item in reversed(others):
                    card(item)


def _jump_annotation(key, item):
    st.session_state[f"{key}:paper"] = item.paper_id
    st.session_state[f"{key}:page:{item.paper_id}"] = item.page
    st.session_state[f"{key}:annotation"] = item.annotation_id
    st.session_state.pop(f"{key}:jump", None)
    st.session_state[f"{key}:jump-count"] = st.session_state.get(f"{key}:jump-count", 0) + 1


def _annotation_card(task, key, item, *, active=False):
    with st.container(border=True):
        if active:
            st.html(f'<span hidden data-rm-active-annotation="{escape(item.annotation_id, quote=True)}"></span>')
            st.markdown("**当前批注**")
        evidence = annotations.matching_evidence(task, item)
        st.caption(f"第 {item.page} 页" + (" · 已加入证据库" if evidence else " · 普通画线"))
        st.text(item.text)
        if item.note:
            st.caption("批注备注")
            st.text(item.note)
        akey = f"{key}:annotation:{item.annotation_id}"
        jump, promote = st.columns(2)
        jump.button("回到画线处", key=akey + ":jump", on_click=_jump_annotation, args=(key, item))
        if promote.button("加入证据库", key=akey + ":promote", disabled=evidence is not None,
                          help="原文和页码会成为证据；批注备注复制为仅本机检索的证据备注。"):
            try:
                annotations.promote(task.task_id, item.annotation_id)
            except (KeyError, ValueError, RuntimeError) as exc:
                st.error(str(exc))
            else:
                st.session_state[f"{key}:notice"] = ("success", "已加入证据库，普通批注仍保留。")
                st.rerun()
        with st.popover("管理批注", key=akey + ":manage"):
            with st.form(akey + ":form"):
                note = st.text_area("编辑批注备注", value=item.note, max_chars=1200, key=akey + ":edit")
                if st.form_submit_button("保存批注备注"):
                    try:
                        annotations.update_note(task.task_id, item.annotation_id, note, expected=item.note)
                    except (ValueError, RuntimeError) as error:
                        st.warning(str(error))
                    else:
                        st.rerun()
            if st.button("删除画线批注", key=akey + ":remove",
                         help="只移除这条普通批注，已加入证据库的原文不会删除。"):
                annotations.delete(task.task_id, item.annotation_id)
                st.session_state.pop(f"{key}:annotation", None)
                st.rerun()


def _annotation_panel(task, key, items, current):
    if not items:
        return
    if current is not None:
        _annotation_card(task, key, current, active=True)
    others = [item for item in reversed(items) if item != current]
    if others:
        label = "其他批注" if current is not None else "阅读批注"
        with st.expander(f"{label}（{len(others)} 条）", expanded=False):
            st.caption("画线和备注仅保存在本机。点击「加入证据库」才会成为写作素材。")
            for item in others:
                _annotation_card(task, key, item)


def _reader_action(task_id, key, paper, page, pages, action):
    """Apply a PDF click/selection before the right-hand form is rendered."""
    if not isinstance(action, dict):
        return
    if action.get("paper") != f"pdf:{task_id}:{paper.paper_id}:{paper.version}":
        return
    if action.get("type") == "clear":
        st.session_state.pop(f"{key}:annotation", None)
        return
    if action.get("type") != "selection":
        return
    selected_page, text = action.get("page"), action.get("text")
    if type(selected_page) is not int or not 1 <= selected_page <= pages:
        return
    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
        return
    st.session_state.pop(f"{key}:annotation", None)
    st.session_state[f"{key}:tool"] = "原句摘录"
    form_key = f"{key}:excerpt:{paper.paper_id}:{paper.version}:{page}"
    st.session_state[f"{form_key}:source"] = str(selected_page)
    st.session_state[f"{form_key}:text"] = text.strip()


def _reader(task: Task, key: str, preview: bool, clicked=None, action=None) -> tuple[Paper, int] | None:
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

    _reader_action(task.task_id, key, paper, page, pages, action)
    marks = () if preview else annotations.for_paper(task.task_id, paper.paper_id, paper.version)
    if isinstance(clicked, str) and any(a.annotation_id == clicked for a in marks):
        st.session_state[f"{key}:annotation"] = clicked
    focused = next((a for a in marks if a.annotation_id == st.session_state.get(f"{key}:annotation")), None)
    if focused:
        _annotation_panel(task, key, marks, focused)

    tool = st.radio("阅读工具", ["原句摘录", "整篇大意", "AI 找原句"], horizontal=True,
                    key=f"{key}:tool")
    if tool == "整篇大意":
        reading_ui.overview(task, paper)
        return paper, page
    if tool == "AI 找原句":
        reading_ui.find_sentences(task, paper)
        return paper, page
    _saved_evidence_panel(task, [e for e in distinct_evidence(task.evidence)
                                 if e.paper_id == selected], key, paper, page)
    _excerpt_form(task, paper, page, original, key, preview)
    if not focused:
        _annotation_panel(task, key, marks, None)
    if task.evidence:
        st.button("用证据写作", icon=":material/edit_note:", width="stretch",
                  on_click=navigate, args=("写作",))
    return paper, page


def _document(task, key, paper, page):
    try:
        marks = annotations.for_paper(task.task_id, paper.paper_id, paper.version)
    except NotImplementedError:
        marks = ()
    target = st.session_state.get(f"{key}:jump")
    item = next((e for e in task.evidence if e.evidence_id == target
                 and e.paper_id == paper.paper_id and e.paper_version == paper.version
                 and e.page == page), None)
    if item:
        review.show_pdf(st, task.task_id, (target, paper, item, st.session_state[f"{key}:jump-count"]),
                        annotations=marks)
        return
    review.render_pdf(st, task.task_id, paper, page, jump=st.session_state.get(f"{key}:jump-count", 0),
                      annotations=marks)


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
    st.subheader("标记原文")
    st.caption("在 PDF 里选中文字。你可以只画线，也可以直接保存为证据。")
    form_key = f"{key}:excerpt:{paper.paper_id}:{paper.version}:{page}"
    if st.session_state.pop(f"{form_key}:reset", False):
        st.session_state.pop(f"{form_key}:source", None)
        st.session_state.pop(f"{form_key}:text", None)
        st.session_state.pop(f"{form_key}:annotation-note", None)
    st.html('<span hidden data-rm-excerpt-form></span>')
    with st.form(form_key, border=False):
        selected_page = st.text_input("摘录所在页", str(page), key=f"{form_key}:source")
        excerpt = st.text_area("选取的原文", height=135, placeholder="在 PDF 中选择文字，或粘贴原文…",
                               key=f"{form_key}:text")
        annotation_note = st.text_input("批注备注（可选）", max_chars=1200, key=f"{form_key}:annotation-note") if not preview else ""
        left, right = st.columns(2)
        underline = left.form_submit_button("画线并保存批注", width="stretch") if not preview else False
        submitted = right.form_submit_button("保存证据", type="primary", width="stretch")
    if original.strip():
        with st.expander(f"查看第 {page} 页纯文本"):
            st.code(original, language=None, wrap_lines=True, height=300)
    if not (submitted or underline):
        return
    try:
        if not selected_page.isdecimal() or int(selected_page) < 1:
            raise ValueError("请输入有效的 PDF 页码。")
        page = int(selected_page)
        original = pdf_parser.read_paper_page(paper, page)
        excerpt = _match_selection(original, excerpt)
        if underline:
            mark = annotations.add(task.task_id, paper.paper_id, paper.version, page, excerpt, annotation_note)
            st.session_state[f"{key}:annotation"] = mark.annotation_id
            st.session_state[f"{form_key}:reset"] = True
            st.session_state[f"{key}:notice"] = ("success", "已保存普通画线批注，未加入证据库。")
            st.rerun()
        item = create_evidence(task, paper.paper_id, page, excerpt)
        save_task(replace(task, evidence=[*task.evidence, item]), preview)
    except DuplicateEvidenceError as error:
        st.info(str(error))
    except (KeyError, ValueError, RuntimeError) as error:
        st.error(f"无法保存证据：{error}")
    else:
        st.session_state[f"{key}:jump"] = item.evidence_id
        st.session_state[f"{key}:jump-count"] = st.session_state.get(f"{key}:jump-count", 0) + 1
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
    index = "全部摘录"
    view = st.session_state.get(view_key, _LIBRARY)
    if view not in (_LIBRARY, _READER, index):
        view = _LIBRARY
    st.session_state.setdefault(view_key, view)
    if st.session_state[view_key] != view:
        st.session_state[view_key] = view

    def tabs():
        names = {_LIBRARY: "文献库", index: "摘录库"}
        if view == _READER:
            names[_READER] = "PDF 阅读"
        st.segmented_control("文献工作区", list(names), format_func=names.get,
                             required=True, key=view_key, label_visibility="collapsed")
        if notice := st.session_state.pop(f"{key}:notice", None):
            kind, message = notice
            (st.error if kind == "error" else st.success)(message)

    if view == _LIBRARY:
        with st.container(key="rm-literature"):
            st.title("文献与摘录")
            st.caption(f"{task.name}　·　{len(task.papers)} 篇论文　·　{len(evidence_items)} 条证据")
            tabs()
            render_library(task, key, preview, reader_view=_READER)
        return
    if view == index:
        tabs()
        excerpts(task_id)
        return

    with st.container(key="rm-pdf-workspace"):
        st.html(Path(__file__).with_name("reader.html"))
        events = _selection(key="rm-selection", height=0, on_annotation_change=lambda: None,
                            on_reader_action_change=lambda: None)
        reader, controls = st.columns([3, 1.25], gap="small")
        with controls, st.container(key="rm-reader-review", border=False):
            tabs()
            selection = _reader(task, key, preview, clicked=events.annotation, action=events.reader_action)
        with reader, st.container(key="rm-reader-document"):
            if selection:
                _document(task, key, *selection)
