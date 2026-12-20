"""临时联调入口，正式 C、D 页面仍通过各自的 render(task_id) 接入。"""

import streamlit as st

from core import database as db, rehearsal
from review import approval, check_ui, trace


def write(task_id: str) -> None:
    task = db.load_task(task_id)
    st.title("写作")
    st.caption("离线彩排使用预写的模拟稿或手动输入，不调用模型。")
    versions = {p.paper_id: p.version for p in task.papers}
    choices = {e.evidence_id: e.text for e in task.evidence if e.paper_version == versions[e.paper_id]}
    if not choices:
        st.info("请先到「文献与证据」保存当前版本的原文。")
        return
    selected = st.multiselect("本次使用的证据", list(choices), default=list(choices),
                              format_func=choices.get, key=f"refs:{task_id}:{task.revision}")
    if not selected:
        return
    refs = tuple(selected)
    suggestion = rehearsal.suggested_claim(task, refs)
    if suggestion:
        st.caption("以下为预写的模拟综述，可修改后保存。")
    text = st.text_area("综述观点", suggestion, height=170, key=f"claim:{task_id}:{task.revision}:{refs}")
    if st.button("保存为待审核观点", key=f"save:{task_id}:{task.revision}", type="primary"):
        rehearsal.add_claim(task, text, refs)
        st.success("已保存。请前往「审核与导出」核对原文。")
        task = db.load_task(task_id)
    for draft in task.drafts:
        st.caption(f"{'摘要' if draft.kind == 'summary' else '综述'} v{draft.version}")
        st.text(draft.claim)


def review(task_id: str) -> None:
    task = db.load_task(task_id)
    refreshed = approval.invalidate_stale(task)
    if refreshed != task:
        task = db.save_task(refreshed)
        st.warning("部分旧审批缺少逐条核对或原文已更新，请重新核对。")
    st.title("审核与导出")
    st.caption("离线彩排仅导出当前批准的综述，使用简式编号引用。单篇摘要和已拒绝的观点不进入正文。")
    labels = {"pending": "待审核", "approved": "已批准", "rejected": "已拒绝"}
    edited = False
    for draft in task.drafts:
        if draft.kind != "synthesis":
            continue
        with st.container(border=True):
            st.subheader(f"综述 v{draft.version}　{labels[draft.status]}")
            key = f"{task_id}:{draft.draft_id}:{draft.version}"
            text = st.text_area("正文", draft.claim, key=f"text:{key}")
            changed = text.strip() != draft.claim
            edited |= changed
            versions = {p.paper_id: p.version for p in task.papers}
            stale = any(e.paper_version != versions[e.paper_id] for e in task.evidence
                        if e.evidence_id in draft.evidence_ids)
            if stale:
                st.warning("来源发生变化，请拒绝此条后重新选取原文。")
            reviewed, ready = (task, False) if changed or stale else check_ui.panel(st, task, draft, key)
            yes, no = st.columns(2)
            if yes.button("保存修改并重新审核" if changed else "批准此条", key=f"yes:{key}",
                          type="primary", disabled=stale or not (ready or changed)):
                rehearsal.review_claim(reviewed, draft.draft_id, text, approve=True)
                st.rerun()
            if no.button("拒绝此条", key=f"no:{key}", disabled=changed):
                rehearsal.review_claim(task, draft.draft_id, text, approve=False)
                st.rerun()
    body = rehearsal.body(task)
    if edited or not body or any(d.status != "approved" for d in body):
        st.info("完成正文逐条审核后，才能批准导出。")
        return
    with st.expander("彩排稿预览", expanded=True):
        trace.preview(st, trace.build(task, body, rehearsal=True))
    if not any(a.draft_id is None for a in task.approvals):
        if st.button("批准本次导出", key=f"approve:{task_id}:{task.revision}", type="primary"):
            rehearsal.approve_export(task)
            st.rerun()
    else:
        st.download_button("下载 Word 彩排稿", rehearsal.export_word(task_id),
                           file_name=f"ResearchMate-{task_id[:8]}.docx",
                           mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                           type="primary")
