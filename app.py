import streamlit as st

from core import database, page as tasks, rehearsal_ui, task_manager
from generation import page as writing
from literature import page as papers
from review import page as review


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

    st.sidebar.title("ResearchMate")
    next_id = st.session_state.pop("next_task", None)
    if next_id in options or st.session_state.get("current_task") not in options:
        st.session_state["current_task"] = next_id if next_id in options else next(iter(options))
    task_id = st.sidebar.selectbox(
        "当前任务", list(options), key="current_task",
        format_func=lambda key: f"{options[key]}  ·  {key[:6]}",
    )
    task = database.load_task(task_id)
    pages = {"任务管理": tasks.render, "文献与证据": papers.render,
             "AI 写作": writing.render, "审核与导出": review.render}
    selected = st.sidebar.radio("工作区", list(pages))
    if task.mode == "mock":
        st.sidebar.caption("模拟任务，写作内容不会发给模型。")
        if st.sidebar.toggle("使用离线彩排页", value=True, key=f"offline:{task_id}"):
            pages["AI 写作"] = rehearsal_ui.write
            pages["审核与导出"] = rehearsal_ui.review
    else:
        st.sidebar.caption("真实任务，向模型发送内容前须单独授权。")
    st.sidebar.caption(f"本机 SQLite 已保存第 {task.revision} 版")
    if selected != "任务管理":
        try:
            task_manager.open_task(task_id)
        except ValueError as exc:
            st.warning(str(exc))
            if selected != "文献与证据":
                return
    pages[selected](task_id)


if __name__ == "__main__":
    main()
