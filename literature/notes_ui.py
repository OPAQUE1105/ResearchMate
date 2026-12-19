"""Private evidence annotations, separate from original quotations."""
import streamlit as st
from functools import partial
from literature import annotations


def editor(task_id, evidence_id, notes, *, surface):
    key = f"evidence-note:{surface}:{task_id}:{evidence_id}"
    previous = notes.get((task_id, evidence_id), "")
    _editor(key, previous, partial(annotations.update_evidence_note, task_id, evidence_id))


def mark_editor(task_id, mark):
    key = f"mark-note:{task_id}:{mark.annotation_id}"
    _editor(key, mark.note, partial(annotations.update_note, task_id, mark.annotation_id))


def _editor(key, previous, save_note):
    open_key = key + ":open"
    if not st.session_state.get(open_key, False):
        if previous:
            st.caption("我的备注")
            st.text(previous)
        st.button("编辑备注" if previous else "添加备注", key=key + ":edit",
                  on_click=lambda: st.session_state.update({open_key: True}))
        return

    st.caption("备注只在本机用于检索，不会发送给模型。")
    with st.form(key + ":form", border=False):
        value = st.text_area("备注", value=previous, max_chars=1200, key=key + ":text",
                             placeholder="写下用途、关键词或自己的判断。")
        save, cancel = st.columns(2)
        submitted = save.form_submit_button("保存备注", width="stretch")
        cancelled = cancel.form_submit_button("取消", width="stretch")
        if cancelled:
            st.session_state.pop(open_key, None)
            st.rerun()
        if submitted:
            try:
                save_note(value, expected=previous)
            except (KeyError, ValueError, RuntimeError) as exc:
                st.warning(str(exc))
            else:
                st.session_state.pop(open_key, None)
                st.rerun()
