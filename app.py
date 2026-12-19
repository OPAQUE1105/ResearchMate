import json

import streamlit as st

from core.config import DEMO_FILE
from core import page as tasks
from literature import page as papers
from generation import page as writing
from review import page as review


def main() -> None:
    st.set_page_config(page_title="ResearchMate", layout="wide")
    pages = {
        "任务管理": tasks,
        "文献与证据": papers,
        "AI 写作": writing,
        "审核与导出": review,
    }
    demo = json.loads(DEMO_FILE.read_text(encoding="utf-8"))
    st.sidebar.title("ResearchMate")
    selected = st.sidebar.radio("工作区", list(pages))
    if selected == "AI 写作":
        writing.render(demo["task_id"])
        return
    st.sidebar.caption("开发预览 · 仅使用合成样例")
    pages[selected].render(demo["task_id"])
    with st.expander("查看联调样例"):
        st.json(demo)


if __name__ == "__main__":
    main()
