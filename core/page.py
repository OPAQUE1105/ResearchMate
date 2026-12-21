from dataclasses import replace

import streamlit as st

from core.navigation import navigate
from core import database as db, onboarding, rehearsal, task_manager


def _switch(task_id: str | None) -> None:
    st.session_state["next_task"] = task_id
    st.rerun()


def _more(task, current_id):
    key = task.task_id
    with st.popover("更多", width="stretch"):
        st.text(task.name)
        name = st.text_input("新名称", task.name, key=f"rename:{key}:{task.revision}").strip()
        if st.button("保存名称", key=f"save:{key}:{task.revision}",
                     disabled=not name or name == task.name):
            db.save_task(replace(task, name=name,
                                 approvals=[a for a in task.approvals if a.draft_id]))
            _switch(current_id)
        if task.consents:
            with st.expander("外发授权记录"):
                for item in task.consents:
                    result = {"unknown": "结果未知，未自动重发", "received": "已收到响应",
                              "failed": "服务返回错误"}.get(item.outcome, "")
                    status = {"pending": "待确认", "denied": "已拒绝", "revoked": "已撤销",
                              "allowed": "已授权", "consumed": "已使用"}.get(item.status, item.status)
                    st.text(" · ".join(filter(None, [item.request_id[:8], item.purpose, item.model, status, result])))
                    if item.endpoint:
                        st.caption(item.endpoint)
        st.divider()
        st.caption("删除后将清除该任务的记录及独占上传文件。")
        confirmed = st.checkbox("确认永久删除该任务", key=f"delete:{key}")
        if st.button("删除任务", disabled=not confirmed, key=f"remove:{key}"):
            task_manager.remove_task(key, confirmed=confirmed)
            _switch(None if key == current_id else current_id)


def render(task_id: str) -> None:
    tasks = [db.load_task(key) for key, _ in db.list_tasks()]
    task = next(t for t in tasks if t.task_id == task_id)
    heading, create = st.columns([4, 1], vertical_alignment="center")
    heading.title("任务管理")
    with create.popover("新建任务", icon=":material/add:", type="primary", width="stretch"):
        with st.form("new-task", border=False, clear_on_submit=True):
            name = st.text_input("任务名称", placeholder="例如，代码生成质量评估")
            mode = st.radio("任务模式", ["模拟", "真实"], index=int(task.mode == "live"), horizontal=True)
            if st.form_submit_button("创建并打开", type="primary", width="stretch"):
                _switch(task_manager.create_task(name, mode="mock" if mode == "模拟" else "live").task_id)
        if task.mode == "mock":
            with st.expander("课堂彩排", expanded=False):
                st.caption("每次创建独立副本，原任务保持不变。")
                if st.button("新建空白任务", width="stretch"):
                    _switch(task_manager.create_task("空白任务").task_id)
                if st.button("打开单篇合成样例", width="stretch"):
                    _switch(rehearsal.create_sample().task_id)
                if st.button("新建三篇完整样例", width="stretch"):
                    _switch(rehearsal.create_complete_sample().task_id)
                st.caption("完整样例使用三篇本地 PDF，预置模拟综述和模拟批准。首次使用请按 README 下载论文。")

    onboarding.render(task)
    st.caption(f"全部任务 · {len(tasks)} 项　　共 {sum(len(t.papers) for t in tasks)} 篇论文")
    for item in tasks:
        active = item.task_id == task_id
        with st.container(border=True, key=f"task-row-{item.task_id}"):
            info, action, menu = st.columns([5, 1.25, 1], vertical_alignment="center")
            with info:
                st.subheader(item.name, anchor=False)
                pending = sum(d.status == "pending" for d in item.drafts)
                st.caption(f"{len(item.papers)} 篇论文　·　{len(item.evidence)} 条证据　·　"
                           f"{len(item.drafts)} 条草稿　·　{pending} 条待审")
            with action:
                if active:
                    st.badge("当前任务", icon=":material/check_circle:", color="green")
                elif st.button("打开任务", key=f"open-task:{item.task_id}", width="stretch"):
                    _switch(item.task_id)
            with menu:
                _more(item, task_id)
            if active:
                with st.container(horizontal=True, gap="small"):
                    st.button("整理文献", icon=":material/library_books:", width="stretch",
                              on_click=navigate, args=("文献库",))
                    st.button("继续写作" if task.drafts else "开始写作", width="stretch",
                              icon=":material/edit_note:", on_click=navigate, args=("写作",))
                if task.mode == "mock" and not task.papers:
                    if st.button("载入三篇论文和原文证据"):
                        rehearsal.load_video_sources(task)
                        st.rerun()
                if task.drafts:
                    with st.expander("最近观点"):
                        for draft in reversed(task.drafts[-3:]):
                            st.text(draft.claim)
