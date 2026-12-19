"""Task-scoped routes shared by the dashboard, writing and reading views."""
import streamlit as st


def navigate(target):
    task_id = st.session_state.current_task
    if target in ("文献库", "证据阅读", "review", "export"):
        st.session_state[f"literature:{task_id}:view"] = target
        target = "文献与审核"
    st.session_state.workspace_page = target


def review_button(*, disabled=False, primary=False):
    st.button("审核与导出", icon=":material/fact_check:", key="workspace-nav:review",
              type="primary" if primary else "secondary", width="stretch", disabled=disabled,
              on_click=navigate, args=("review",))
