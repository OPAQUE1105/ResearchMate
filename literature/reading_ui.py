from dataclasses import replace
from uuid import uuid4

import streamlit as st

from core import database
from core.models import Overview
from generation import live, live_ui
from review import consent
from literature import reading
from literature.evidence import create_evidence


def _assistant(task, kind, value, key, label):
    if task.mode != "live":
        return
    if not st.button(label, key=key + ":generate", disabled=not value.strip()):
        return
    try:
        req = reading.request_for(task, kind, value)
        consent.preview_request(req)
        consent.decide_consent(req, allow=True)
        with st.spinner("等待模型返回…"):
            result = live.send(req)
        try:
            live_ui.record(req, result)
        except OSError:
            st.warning("用量记录写入失败。")
        return reading.parse_result(kind, result.text)
    except (PermissionError, ValueError, RuntimeError, OSError) as exc:
        st.error(str(exc))


def search_box(task, key, *, placeholder, label="搜索", initial="", assist=True):
    """One explicit search action, with local results even when AI is unavailable."""
    assisted = assist and task.mode == "live"
    saved = st.session_state.get(key, ("", [], ""))
    with st.form(key + ":form", border=False):
        field, action = st.columns([3, 1.2], vertical_alignment="bottom")
        query = field.text_input(label, value=saved[0] or initial, placeholder=placeholder,
                                 max_chars=500, key=key + ":q").strip()
        submitted = action.form_submit_button("搜索", icon=":material/search:",
                                              type="primary", width="stretch")
        if assisted:
            st.caption(f"AI 辅助搜索 · 搜索词发送至{live.provider_label()}，论文和摘录在本机检索。")

    if submitted:
        terms = reading.local_terms(query)
        notice = ""
        if query and assisted:
            try:
                req = reading.request_for(task, "search", query)
                consent.preview_request(req)
                consent.decide_consent(req, allow=True)
                with st.spinner("正在搜索…"):
                    result = live.send(req)
                try:
                    live_ui.record(req, result)
                except OSError:
                    st.warning("用量记录写入失败。")
                terms = list(dict.fromkeys(terms + reading.parse_result("search", result.text)))
            except (PermissionError, ValueError, RuntimeError, OSError):
                notice = "AI 暂不可用，已显示本地关键词匹配结果。"
        saved = st.session_state[key] = (query, terms, notice)
    if saved[2]:
        st.caption(saved[2])
    return saved[0], saved[1]


def overview(task, paper):
    key = f"note:{task.task_id}:{paper.paper_id}:{paper.version}"
    old = next((n for n in task.overviews if n.paper_id == paper.paper_id
                and n.paper_version == paper.version), None)
    st.caption("概括研究问题、方法、结论与局限。大意单独保存，不作为原文引证。")
    if task.mode == "live":
        st.caption("点击生成将向模型发送该 PDF 各页可提取的文字。")
        generated = _assistant(task, "overview", paper.paper_id, key, "生成整篇大意")
        if generated:
            st.session_state[key + ":proposal"] = generated
    if proposal := st.session_state.get(key + ":proposal"):
        st.text(proposal)
        if st.button("采用到编辑框", key=key + ":apply"):
            st.session_state[key] = proposal
            st.session_state[key + ":assisted"] = True
            st.session_state.pop(key + ":proposal")
    if key not in st.session_state:
        st.session_state[key] = old.text if old else ""
    text = st.text_area("整篇大意", key=key, height=245).strip()
    if st.button("保存大意", key=key + ":save", type="primary", disabled=not text):
        note = Overview(old.note_id if old else uuid4().hex, paper.paper_id, paper.version,
                        text, st.session_state.get(key + ":assisted", bool(old and old.assisted)))
        current = database.load_task(task.task_id)
        if current.overviews != task.overviews:
            st.error("大意已在其他窗口修改，请重新打开。")
            return
        database.save_task(replace(current, overviews=[n for n in task.overviews if n != old] + [note]))
        st.success("已保存到全部摘录。")


def find_sentences(task, paper):
    key = f"passage:{task.task_id}:{paper.paper_id}:{paper.version}"
    query, terms = search_box(task, key, label="想找什么原文？",
                              placeholder="例如，作者怎样评估模型的泛化能力？")
    if not terms:
        return
    hits = reading.passages(paper, terms)
    if not hits:
        st.info("没有匹配的原句，请换个问题。")
    for index, (_, page, text) in enumerate(hits):
        st.caption(f"PDF 第 {page} 页")
        st.text(text)
        if st.button("保存并定位原文", key=f"{key}:hit:{index}"):
            current = database.load_task(task.task_id)
            if paper not in current.papers:
                raise ValueError("来源已改变，请刷新。")
            try:
                item = create_evidence(current, paper.paper_id, page, text)
                current = database.save_task(replace(current, evidence=[*current.evidence, item]))
            except ValueError as error:
                st.info(str(error))
                continue
            st.session_state[f"literature:{task.task_id}:pending-hit"] = item.evidence_id
            st.rerun()
