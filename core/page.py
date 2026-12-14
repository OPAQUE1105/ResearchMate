def render(task_id: str) -> None:
    import streamlit as st

    st.header("任务管理")
    st.caption(f"样例任务 {task_id} · 成员 A")
    st.info("页面待开发。任务清单见 docs/A_core.md")
