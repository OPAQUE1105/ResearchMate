"""独立模拟工作区，数据库接入前按浏览器会话隔离。"""
import json
from dataclasses import asdict, replace

from core.models import Task
from generation.prompts import build_request
from generation.qwen_client import generate, sample_task
from generation.summary import parse_summary
from generation.synthesis import parse_synthesis


def save_changes(task: Task, edits: dict[str, str]) -> Task:
    drafts = []
    changed = set()
    for draft in task.drafts:
        text = edits.get(draft.draft_id, draft.claim).strip()
        if not text:
            raise ValueError("观点不能为空，原草稿已保留。")
        if text != draft.claim:
            changed.add(draft.draft_id)
            draft = replace(draft, claim=text, version=draft.version + 1, status="pending")
        drafts.append(draft)
    if not changed:
        return task
    approvals = [a for a in task.approvals if a.draft_id and a.draft_id not in changed]
    return replace(task, drafts=drafts, approvals=approvals)


def render(task_id: str) -> None:
    import streamlit as st

    key = f"writing:sample:{task_id}"
    if key not in st.session_state:
        st.session_state[key] = sample_task()
    task = st.session_state[key]
    papers = {p.paper_id: p for p in task.papers}
    evidence = {e.evidence_id: e for e in task.evidence}

    def label(i):
        e = evidence[i]
        return f"{papers[e.paper_id].title.split(':')[0]} · 第 {e.page} 页"

    st.header("AI 写作")
    st.caption(f"{task.name}　·　B 提供的证据　·　本地模拟，无外发和费用")
    st.info("中文内容来自预写释义，仅概括所选片段。草稿保留在本次会话中，关闭前请下载。")
    left, right = st.columns([2, 3], gap="large")
    with left:
        st.subheader("选择证据")
        mode = st.radio("写作类型", ["跨篇综述", "单篇摘要"], horizontal=True)
        if mode == "单篇摘要":
            kind = "summary"
            ids = (st.selectbox("选择论文", list(evidence), format_func=label),)
        else:
            kind = "synthesis"
            ids = tuple(st.multiselect("至少选择两篇论文", list(evidence),
                                       default=list(evidence), format_func=label))
        for i in ids:
            with st.expander(label(i)):
                st.caption(i)
                st.write(evidence[i].text)
        try:
            request = st.session_state.get(key + ":preview")
            if request is None or request.kind != kind or request.evidence_ids != ids:
                request = build_request(task, kind, ids, model="mock", endpoint="local://mock")
                st.session_state[key + ":preview"] = request
        except ValueError as error:
            st.warning(str(error))
        else:
            with st.expander("完整请求预览"):
                st.json(asdict(request))
            if st.button("模拟生成", type="primary"):
                del st.session_state[key + ":preview"]
                try:
                    result = generate(request)
                    new = ([parse_summary(task, request, result)] if kind == "summary"
                           else parse_synthesis(task, request, result))
                    task.drafts.extend(new)
                    st.success(f"已添加 {len(new)} 条待审核观点。")
                except (ValueError, PermissionError) as error:
                    st.error(str(error))
    with right:
        st.subheader(f"草稿 · {len(task.drafts)} 条观点")
        if not task.drafts:
            st.caption("选择左侧证据并点击「模拟生成」，即可编辑中文观点、核对原文。")
            return
        edits = {}
        for n, draft in enumerate(task.drafts, 1):
            with st.container(border=True):
                title = "摘要" if draft.kind == "summary" else "综述"
                st.caption(f"{title} {n}　·　模拟　·　待审核　·　v{draft.version}")
                edits[draft.draft_id] = st.text_area(
                    f"观点 {n}", value=draft.claim, key=f"{key}:{draft.draft_id}:{draft.version}")
                for i in draft.evidence_ids:
                    with st.expander(f"{i} · {label(i)}"):
                        st.write(papers[evidence[i].paper_id].title)
                        st.write(evidence[i].text)
        if st.button("保存修改"):
            try:
                updated = save_changes(task, edits)
                if updated is not task:
                    st.session_state[key] = updated
                    st.rerun()
                st.success("当前内容已保存。")
            except ValueError as error:
                st.error(str(error))
        dirty = any(edits[d.draft_id].strip() != d.claim for d in task.drafts)
        if dirty:
            st.caption("下载前请先保存修改。")
        st.download_button("下载模拟草稿与证据（JSON）", json.dumps(asdict(task), ensure_ascii=False, indent=2),
                           file_name="video-physics-mock.json", mime="application/json", disabled=dirty)
