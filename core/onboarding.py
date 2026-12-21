"""本机新手引导。步骤只读已保存的任务，不代替用户确认、授权或导出。"""
from dataclasses import dataclass

import streamlit as st

from core import database as db, rehearsal
from core.models import Task
from core.navigation import navigate
from review.approval import body


_STEPS = ("准备论文", "保存原句", "写下观点", "核对依据", "导出 Word")


@dataclass(frozen=True)
class Step:
    number: int
    instruction: str
    target: str
    action: str


def next_step(task: Task) -> Step:
    """按有效证据和可导出的正文推算进度，不另存可能过期的完成标记。"""
    live = task.mode == "live"
    versions = {p.paper_id: p.version for p in task.papers}
    current = {e.evidence_id for e in task.evidence if versions.get(e.paper_id) == e.paper_version}
    if not current:
        if not any(p.pdf_path for p in task.papers):
            return Step(1, "在「导入论文」上传一份能选中文字的 PDF，核对标题后点「导入 PDF」。"
                        "已有书目也可以点「附加 PDF」。", "文献库", "去导入论文")
        tip = "来源已更新，请从新版 PDF 重新摘录。" if task.evidence else ""
        return Step(2, tip + "打开论文，在「原句摘录」选中一句原文，点「保存证据」。只保存批注不会加入证据库。",
                    "证据阅读", "去阅读")
    drafts = body(task)
    if not drafts:
        if live:
            tip = "选择「自己写」，把证据「加入本段引用」，写一句话并点「保存为待审核段落」。"
        else:
            tip = "选好摘录，在「手写综述观点」中写一句话，点「保存为待审核观点」。单篇摘要不会进入正文。"
        return Step(3, tip, "写作", "去写作")
    review = "写作" if live else "review"
    if any(not current.issuperset(d.evidence_ids) for d in drafts):
        tip = ("在「历史草稿」打开旧段落，换成新版摘录并保存修改。" if live else
               "原文版本已变。在「审核」拒绝引用旧版的段落，再用新版证据写作。")
        return Step(4, tip, review, "处理旧引用")
    if any(d.status != "approved" for d in drafts):
        tip = ("在「历史草稿」选待确认的段落。" if live else "进入「审核」，逐条对照原句。")
        confirm = "确认这段" if live else "批准此条"
        return Step(4, tip + f"检查数字、范围和例外。只有每句都有充分依据，才选「完全支持」并点「{confirm}」。",
                    review, "去核对")
    target = "export" if live else "review"
    if any(a.draft_id is None for a in task.approvals):
        download = "下载 Word" if live else "下载 Word 彩排稿"
        return Step(6, f"正文已确认。在导出区点「{download}」，试着从文末的证据附录找回原句和页码。",
                    target, "去下载")
    tip = ("进入「整篇导出」，检查正文、参考文献和证据附录，再点「确认本次正文」。" if live else
           "在「审核」下方检查彩排稿预览，核实原句、页码和引用，再点「批准本次导出」。")
    return Step(5, tip, target, "去预览")


def _route(task_id):
    page = st.session_state.workspace_page
    if page == "文献与摘录":
        return st.session_state.get(f"literature:{task_id}:view", "文献库")
    if page == "写作":
        stage = st.session_state.get(f"writing:{task_id}:view", "write")
        return "写作" if stage == "write" else stage
    return page


def _close():
    db.dismiss_guide()
    st.session_state["guide:welcome"] = None
    st.session_state.pop("guide:task", None)
    st.rerun()


def sidebar(task: Task) -> None:
    state = st.session_state
    if state.get("guide:task") not in (None, task.task_id):
        state.pop("guide:task")
    if "guide:welcome" not in state:
        state["guide:welcome"] = "任务管理" if not db.guide_state()[0] else None
    active = state.get("guide:task") == task.task_id
    with st.sidebar:
        if active:
            if st.button("退出引导", icon=":material/close:", width="stretch", key="guide-exit"):
                _close()
        elif st.button("新手引导", icon=":material/explore:", width="stretch", key="guide-open"):
            state["guide:welcome"] = state.workspace_page


def _start(task, practice=False):
    st.session_state["guide:welcome"] = None
    st.session_state["guide:task"] = task.task_id
    st.session_state["next_task"] = task.task_id
    st.session_state["guide:practice"] = practice
    if task.task_id != st.session_state.current_task or _route(task.task_id) == "任务管理":
        navigate(next_step(task).target, task_id=task.task_id)
    st.rerun()


def _welcome(task):
    _, practice_id = db.guide_state()
    st.markdown("**新手引导**")
    st.subheader("从一句原文到第一份 Word", anchor=False)
    st.write("用一页示例练习摘录、写作和核对，或跟随当前任务继续。示例单独保存在本机，无需密钥，不调用模型。")
    if st.session_state.workspace_page != "任务管理":
        st.caption("切换到示例前，请先保存当前编辑。")
    with st.container(horizontal=True):
        if st.button("继续示例练习" if practice_id else "开始示例练习", key="guide-practice",
                     icon=":material/play_arrow:", type="primary"):
            practice = db.load_task(practice_id) if practice_id else rehearsal.create_practice()
            _start(practice, True)
        if task.task_id != practice_id:
            if st.button("引导当前任务", key="guide-current"):
                db.dismiss_guide()
                _start(task)
        if st.button("暂时跳过", type="tertiary", key="guide-skip"):
            _close()


def active(task_id: str) -> bool:
    return st.session_state.get("guide:task") == task_id


def _progress(step: Step, compact: bool) -> None:
    done = step.number > len(_STEPS)
    title = "已可下载" if done else _STEPS[step.number - 1]
    position = min(step.number, len(_STEPS))
    items = []
    for i, label in enumerate(_STEPS, 1):
        state = "done" if i < step.number else "now" if i == step.number else ""
        items.append(f'<li class="{state}"><b>{"✓" if i < step.number else i}</b>{label}</li>')
    st.html(f'<div class="rm-guide-progress"><strong>新手引导</strong>'
            f'<span>{position} / {len(_STEPS)}　{title}</span>'
            + ("" if compact else f'<ol>{"".join(items)}</ol>') + '</div>')


def render(task: Task, *, reader=False) -> None:
    state = st.session_state
    if "workspace_page" not in state:
        return
    route = _route(task.task_id)
    if (route == "证据阅读") != reader:
        return
    welcome = state.get("guide:welcome") == state.workspace_page
    if not welcome and not active(task.task_id):
        return
    with st.container(key="rm-guide"):
        if welcome:
            _welcome(task)
            return
        step = next_step(task)
        _progress(step, reader)
        instruction = step.instruction
        example = state.get("guide:practice") and len(task.papers) == 1 and task.papers[0].version == 1
        fill = False
        if reader and step.number == 2:
            instruction = "选中一句原文，在「原句摘录」检查文字和页码，点「保存证据」。"
            if example:
                fill = True
                instruction = "示例已导入。选中写有学生人数的英文原句，或点下方按钮填入，再点「保存证据」。"
        if example and step.number == 3:
            instruction = "在「手写综述观点」写出样本人数，核对后点「保存为待审核观点」。单篇摘要不进入正文。"
        if reader and step.number == 3:
            instruction = "证据已经保存。下一步，用这条原文写一句有依据的观点。"
        st.write(instruction)
        if fill and st.button("填入示例原句", key="guide-fill"):
            state[f"guide:fill:{task.task_id}"] = True
            st.html('<span hidden data-rm-guide-scroll="excerpt"></span>')
        if reader and step.number == 3:
            st.html('<span hidden data-rm-guide-scroll="writing"></span>')
        if task.mode == "live" and step.number <= 4:
            st.caption("真实模式下，AI 搜索和生成可能直接发送内容并计费。手写无需调用模型。")
        if route != step.target:
            st.button(step.action, key="guide-next", on_click=navigate, args=(step.target,),
                      icon=":material/arrow_forward:")
        elif step.number == 6:
            if st.button("完成引导", key="guide-finish", icon=":material/check:"):
                _close()
