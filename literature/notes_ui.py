"""Private evidence annotations, separate from original quotations."""
import streamlit as st
from core import database


def editor(task_id, evidence_id, notes, *, surface):
    key = f"evidence-note:{surface}:{task_id}:{evidence_id}"
    previous = notes.get((task_id, evidence_id), "")
    if previous:
        st.caption("我的备注")
        st.text(previous)
    with st.popover("编辑备注" if previous else "添加备注", key=key):
        st.caption("仅在本机用于检索，不会作为原文或发送给模型。")
        with st.form(key + ":form"):
            value = st.text_area("备注", value=previous, max_chars=1200, key=key + ":text",
                                 placeholder="写下用途、关键词或自己的判断。")
            if st.form_submit_button("保存备注"):
                try:
                    database.save_evidence_note(task_id, evidence_id, value, expected=previous)
                except (KeyError, ValueError, RuntimeError) as exc:
                    st.warning(str(exc))
                else:
                    st.rerun()
