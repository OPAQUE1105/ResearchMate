"""Task-scoped routes shared by the dashboard, writing and reading views."""
import streamlit as st


def navigate(target, draft_id=None, *, task_id=None):
    task_id = task_id or st.session_state.current_task
    if target == "AI 写作":
        target = "写作"
    if target in ("文献库", "证据阅读", "全部摘录"):
        st.session_state[f"literature:{task_id}:view"] = target
        target = "文献与摘录"
    elif target in ("review", "export", "写作"):
        st.session_state[f"writing:{task_id}:view"] = "write" if target == "写作" else target
        if target == "review" and draft_id:
            st.session_state[f"review-draft:{task_id}"] = draft_id
        target = "写作"
    st.session_state.workspace_page = target


def review_button(*, disabled=False, primary=False, draft_id=None):
    st.button("审核与导出", icon=":material/fact_check:", key="workspace-nav:review",
              type="primary" if primary else "secondary", width="stretch", disabled=disabled,
              on_click=navigate, args=("review", draft_id))
