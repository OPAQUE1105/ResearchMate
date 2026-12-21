from collections import Counter
from pathlib import Path

import streamlit as st

from core import database, onboarding, page as tasks, settings_page, task_manager
from generation import live_ui, page as writing
from literature import page as papers
from core.navigation import navigate


_NAVIGATION = {
    "任务管理": ("tasks", ":material/folder_open:"),
    "文献与摘录": ("sources", ":material/library_books:"),
    "写作": ("writing", ":material/edit_note:"),
    "模型设置": ("settings", ":material/settings:"),
}


def main() -> None:
    st.set_page_config(page_title="ResearchMate", layout="wide")
    try:
        database.init_db()
        _workspace()
    except KeyError:
        st.error("记录已不存在，请刷新任务列表。")
    except (ValueError, PermissionError, RuntimeError) as exc:
        st.error(str(exc))
    except OSError:
        st.error("无法读写本地文件，请检查 data 目录权限。")


def _workspace() -> None:
    options = dict(database.list_tasks())
    if not options:
        first = task_manager.create_task("空白任务")
        options[first.task_id] = first.name

    st.html(Path(__file__).with_name("workspace.html"), unsafe_allow_javascript=True)
    st.sidebar.title("ResearchMate")
    name_counts = Counter(options.values())
    next_id = st.session_state.pop("next_task", None)
    if next_id in options or st.session_state.get("current_task") not in options:
        st.session_state["current_task"] = next_id if next_id in options else next(iter(options))
    task_id = st.sidebar.selectbox(
        "当前任务", list(options), key="current_task", on_change=navigate, args=("任务管理",),
        format_func=lambda key: f"{options[key]} · {key[:6]}" if name_counts[options[key]] > 1 else options[key],
    )
    task = database.load_task(task_id)
    pages = {"任务管理": tasks.render, "文献与摘录": papers.render,
             "写作": writing.render, "模型设置": settings_page.render}
    mode = "模拟模式" if task.mode == "mock" else "真实模式"
    st.sidebar.caption(f"{mode} · 已保存到本机")
    st.sidebar.caption("工作区")
    selected = st.session_state.setdefault("workspace_page", "任务管理")
    if selected == "AI 写作":
        navigate("写作")
        selected = st.session_state.workspace_page
    elif selected == "全部摘录":
        navigate("全部摘录")
        selected = st.session_state.workspace_page
    elif selected == "文献与审核":
        previous = st.session_state.get(f"literature:{task_id}:view", "文献库")
        navigate(previous if previous in ("文献库", "证据阅读", "review", "export") else "文献库")
        selected = st.session_state.workspace_page
    elif selected not in pages:
        selected = st.session_state.workspace_page = "任务管理"
    for label, (route, icon) in _NAVIGATION.items():
        st.sidebar.button(
            label, icon=icon, width="stretch",
            type="primary" if selected == label else "secondary",
            key=f"workspace-nav:{route}",
            on_click=navigate, args=("文献库" if route == "sources" else label,),
        )
    onboarding.sidebar(task)
    if selected != "任务管理":
        onboarding.render(task)
    live_ui.begin_page(task_id, selected)
    if selected not in ("任务管理", "模型设置"):
        try:
            task_manager.open_task(task_id)
        except ValueError as exc:
            st.warning(str(exc))
            if selected != "文献与摘录":
                return
    pages[selected](task_id)
    live_ui.end_page()


if __name__ == "__main__":
    main()
