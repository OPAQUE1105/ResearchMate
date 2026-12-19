from dataclasses import replace

import streamlit as st

from core import database as db, rehearsal, task_manager


def _switch(task_id: str | None) -> None:
    st.session_state["next_task"] = task_id
    st.rerun()


def render(task_id: str) -> None:
    st.title("任务管理")
    try:
        task = task_manager.open_task(task_id)
    except ValueError as exc:
        st.warning(str(exc))
        task = db.load_task(task_id)

    current, actions = st.columns([1.5, 1], gap="large")
    with current:
        with st.container(border=True):
            st.subheader(task.name)
            st.caption(f"任务 ID  {task.task_id}")
            for column, label, items in zip(st.columns(4), ("论文", "证据", "草稿", "批准记录"),
                                            (task.papers, task.evidence, task.drafts, task.approvals)):
                column.metric(label, len(items))
            if task.drafts:
                labels = {"approved": "已批准", "pending": "待审核", "rejected": "已拒绝"}
                for draft in task.drafts:
                    kind = "摘要" if draft.kind == "summary" else "综述"
                    st.caption(f"{kind} v{draft.version}　{labels[draft.status]}　{len(draft.evidence_ids)} 条证据")
                    st.text(draft.claim)
                if any(a.draft_id is None for a in task.approvals):
                    st.caption("已保存最终批准记录，导出时将重新核验。")
            elif not task.papers:
                st.info("从左侧「文献与证据」导入 PDF，然后保存原文证据。")
            else:
                st.caption("通过「文献与证据」回查原文，再到「AI 写作」整理观点。")
            if task.consents:
                with st.expander("外发授权记录"):
                    for item in task.consents:
                        st.text(f"{item.request_id}   {item.status}")
            if task.mode == "mock" and not task.papers:
                if st.button("载入三篇论文和原文证据", type="primary"):
                    rehearsal.load_video_sources(task)
                    st.rerun()

        with st.expander("修改任务名称"):
            name = st.text_input("新名称", task.name, key=f"rename:{task_id}:{task.revision}")
            if st.button("保存名称", key=f"save:{task_id}:{task.revision}", disabled=name.strip() == task.name):
                db.save_task(replace(task, name=name.strip(),
                                     approvals=[a for a in task.approvals if a.draft_id]))
                _switch(task_id)
        with st.expander("删除当前任务"):
            st.caption("将清除当前任务的记录和独占上传文件。共享演示论文与已下载的 Word 会保留。")
            confirmed = st.checkbox("确认永久删除当前任务", key=f"delete:{task_id}")
            if st.button("删除任务", disabled=not confirmed, key=f"remove:{task_id}"):
                task_manager.remove_task(task_id, confirmed=confirmed)
                _switch(None)

    with actions:
        with st.container(border=True):
            st.subheader("新建任务")
            with st.form("new-task", border=False, clear_on_submit=True):
                name = st.text_input("任务名称", placeholder="例如，视频生成中的物理一致性")
                mode = st.radio("任务模式", ["模拟", "真实"], horizontal=True)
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
