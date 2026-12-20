from dataclasses import replace
from uuid import uuid4

import streamlit as st

from core import database
from core.config import load_settings
from core.models import Overview
from generation import consent, live, live_ui
from literature import reading
from literature.evidence import create_evidence


def _assistant(task, kind, value, key, start, label):
    request = live_ui.request_panel(
        task, key, value, start, lambda: reading.request_for(task, kind, value), label)
    if request is None:
        return None
    return _run_reading_request(request)


def _run_reading_request(request):
    with st.spinner("等待模型返回…"):
        result = live.send(request)
    try:
        live_ui.record(request, result)
    except OSError:
        pass
    return reading.parse_result(request.kind, result.text)


def _search_with_ai(task, query):
    # Explicitly submitting in AI mode is a one-time authorization for this
    # query only. The model client still validates and consumes the exact request.
    settings = load_settings()
    if not live.valid_api_key(settings.get(live.key_name(settings.get("LLM_PROVIDER", "qwen")), "")):
        raise ValueError("请在「模型设置」中填写有效的 API Key。")
    request = replace(reading.request_for(task, "search", query), purpose="扩展搜索词")
    consent.preview_request(request)
    try:
        consent.decide_consent(request, allow=True)
        return _run_reading_request(request)
    except (PermissionError, ValueError, RuntimeError, OSError):
        try:
            consent.revoke_consent(request.task_id, request.request_id)
        except PermissionError:
            pass  # Already consumed or invalidated; it cannot be sent again.
        raise


def search_box(task, key, *, placeholder, label="搜索词", initial="", assist=True):
    assisted = assist and task.mode == "live"
    saved = st.session_state.get(key, ("", [], ""))
    columns = st.columns([3, 1.8, 1.25] if assisted else [3, 1.25],
                         vertical_alignment="bottom")
    query = columns[0].text_input(label, value=saved[0] or initial, placeholder=placeholder,
                                  max_chars=500, key=key + ":q").strip()
    mode = columns[1].segmented_control(
        "搜索方式", ("本地", "AI"), default="本地", selection_mode="single",
        key=key + ":mode", width="stretch") if assisted else "本地"
    submitted = columns[-1].button("搜索", key=key + ":go", type="primary", width="stretch")
    use_ai = assisted and mode == "AI"
    if submitted and (not use_ai or query):
        saved = st.session_state[key] = (query, reading.local_terms(query), "")
    if assisted:
        st.caption("AI 仅发送搜索词和检索指令；论文正文和备注留在本机。" if use_ai else "本地搜索不外发。")
    if use_ai and submitted:
        if not query:
            st.info("先输入搜索词。")
        else:
            try:
                terms = _search_with_ai(task, query)
                saved = st.session_state[key] = (query, list(dict.fromkeys(saved[1] + terms)), "")
            except (PermissionError, ValueError, RuntimeError, OSError) as exc:
                notice = f"AI 暂不可用，已显示本地关键词匹配结果。{exc}"
                saved = st.session_state[key] = (query, reading.local_terms(query), notice)
    if saved[2]:
        st.caption(saved[2])
    return saved[0], saved[1]


def overview(task, paper):
    key = f"note:{task.task_id}:{paper.paper_id}:{paper.version}"
    old = next((n for n in task.overviews if n.paper_id == paper.paper_id
                and n.paper_version == paper.version), None)
    st.caption("概括研究问题、方法、结论与局限。大意单独保存，不作为原文引证。")
    if task.mode == "live":
        st.caption("确认后会发送该 PDF 各页可提取的文字，请先检查完整内容。")
        start = st.button("生成整篇大意", key=key + ":generate")
        try:
            generated = _assistant(task, "overview", paper.paper_id, key, start, "生成整篇大意")
            if generated:
                st.session_state[key + ":proposal"] = generated
        except (PermissionError, ValueError, RuntimeError, OSError) as exc:
            st.warning(str(exc))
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
