"""读取 B 保存的证据，按 A 的任务版本保存生成结果与编辑。"""
import json
from dataclasses import asdict, replace

from core import database as db, rehearsal
from core.models import Task
from literature.evidence import distinct_evidence, resolve_evidence
from generation import live_ui
from generation.prompts import build_request
from generation.qwen_client import generate
from generation.summary import parse_summary
from generation.synthesis import parse_synthesis


def save_changes(task: Task, edits: dict[str, str]) -> Task:
    drafts = []
    changed = set()
    for draft in task.drafts:
        text = edits.get(draft.draft_id, draft.claim).strip()
        if not text:
            raise ValueError("观点不能为空，原草稿已保留。")
        if text != draft.claim:
            changed.add(draft.draft_id)
            draft = replace(draft, claim=text, version=draft.version + 1, status="pending")
        drafts.append(draft)
    if not changed:
        return task
    approvals = [a for a in task.approvals if a.draft_id and a.draft_id not in changed]
    return replace(task, drafts=drafts, approvals=approvals)


def _save_generated(task, request):
    for ref in request.evidence_ids:
        resolve_evidence(task, ref)
    result = generate(request)
    if request.mode == "live":
        # 授权事务已递增 revision，不能再使用发送前的快照保存。
        task = db.load_task(task.task_id)
        try:
            live_ui.record(request, result)
        except OSError:
            import streamlit as st
            st.session_state[f"writing:{task.task_id}:usage_error"] = True
    drafts = ([parse_summary(task, request, result)] if request.kind == "summary"
              else parse_synthesis(task, request, result))
    # save_task 在单一事务中检查 revision，失效时整批拒绝。
    return db.save_task(replace(task, drafts=[*task.drafts, *drafts]))


def _manual_suggestion(task, ids):
    if task.mode != "mock":
        return ""
    # 彩排的单篇预填只按原文匹配，先用 C 的来源规则确认这些摘录。
    kind = "summary" if len(ids) == 1 else "synthesis"
    try:
        generate(build_request(task, kind, ids, model="mock", endpoint="local://mock"))
    except ValueError:
        return ""
    return rehearsal.suggested_claim(task, ids)


def render(task_id: str) -> None:
    import streamlit as st

    task = db.load_task(task_id)
    key = f"writing:{task_id}"
    st.header("AI 写作")
    st.caption(f"{task.name}　·　{len(task.evidence)} 条证据　·　{len(task.drafts)} 条草稿")
    real = task.mode == "live"
    if real:
        st.caption("真实任务 · 北京地域。仅在点击发送后调用 Qwen，预览和手写不会外发。")
        if st.session_state.pop(key + ":usage_error", False):
            st.warning("本次用量记录写入失败，请查阅百炼控制台。")
        live_ui.show_metrics(task)
    else:
        st.caption("本地模拟，仅按已收录的原文匹配预写内容。其他摘录可手写观点，不会发送给模型。")
    if message := st.session_state.pop(key + ":notice", None):
        st.success(message)

    papers = {p.paper_id: p for p in task.papers}
    evidence = {e.evidence_id: e for e in task.evidence}
    current = [e.evidence_id for e in distinct_evidence(task.evidence)
               if papers[e.paper_id].version == e.paper_version]

    def label(i):
        e = evidence[i]
        location = f"第 {e.page} 页" if e.page else "摘要"
        return f"{papers[e.paper_id].title} · {location} · {i[:8]}"

    def saved(message):
        st.session_state[key + ":notice"] = message
        st.rerun()

    left, right = st.columns([2, 3], gap="large")
    with left:
        st.subheader("选择证据")
        if not current:
            if real:
                live_ui.discard_preview(task)
            if real and not task.papers and st.button("载入三篇演示论文（仅本地）"):
                live_ui.import_sources(task)
                saved("演示证据已载入，尚未发送。")
            st.info("请先到「文献与证据」保存当前版本的原文，或在「任务管理」载入演示论文。")
        else:
            multiple = len({evidence[i].paper_id for i in current}) > 1
            kind = st.radio("写作类型", ["跨篇综述", "单篇摘要"], index=0 if multiple else 1,
                            horizontal=True, key=key + ":kind")
            if kind == "单篇摘要":
                one = st.selectbox("选择摘录", current, format_func=label, key=key + ":one")
                ids = (one,)
            else:
                ids = tuple(st.multiselect("至少选择两篇论文", current, default=current,
                                           format_func=label, key=key + ":many"))
            for i in ids:
                with st.expander(label(i)):
                    st.text(evidence[i].text)
            try:
                operation = "summary" if kind == "单篇摘要" else "synthesis"
                if real:
                    live_ui.controls(task, operation, ids, _save_generated)
                else:
                    preview = st.session_state.get(key + ":preview")
                    if not preview or preview[:3] != (task.revision, operation, ids):
                        request = build_request(task, operation, ids, model="mock", endpoint="local://mock")
                        st.session_state[key + ":preview"] = (task.revision, operation, ids, request)
                    else:
                        request = preview[3]
                    with st.expander("完整请求预览"):
                        st.json(asdict(request))
                    if st.button("模拟生成", type="primary", key=f"{key}:generate:{task.revision}"):
                        updated = _save_generated(task, request)
                        saved(f"已保存 {len(updated.drafts) - len(task.drafts)} 条模拟草稿。")
            except (ValueError, RuntimeError, PermissionError) as exc:
                st.warning(str(exc))

            if ids:
                with st.expander("手写综述观点", expanded=not multiple):
                    # 同一任务和证据组合的手写内容独立于授权导致的数据库版本递增。
                    buffer = f"{key}:manual:{ids}"
                    widget = buffer + ":input"
                    if st.session_state.pop(buffer + ":clear", False):
                        st.session_state.pop(widget, None)
                        st.session_state[buffer] = ""
                    if widget not in st.session_state:
                        if buffer not in st.session_state:
                            st.session_state[buffer] = _manual_suggestion(task, ids)
                        st.session_state[widget] = st.session_state[buffer]

                    def remember():
                        st.session_state[buffer] = st.session_state[widget]

                    text = st.text_area("综述观点", key=widget, on_change=remember)
                    if st.button("保存为待审核观点", key=f"{key}:add:{task.revision}"):
                        if text.strip():
                            if real:
                                live_ui.manual(task, text, ids)
                            else:
                                rehearsal.add_claim(task, text, ids)
                            st.session_state[buffer + ":clear"] = True
                            saved("已保存待审核观点。")
                        else:
                            st.warning("请先填写综述观点。")

    with right:
        st.subheader("已保存草稿")
        if not task.drafts:
            st.caption("生成或手写后会自动保存到当前任务。")
            return
        if real:
            st.caption("已从本地数据库读取。请对照原文核实每条观点，正式审核与导出等待 D 接入。")
        else:
            st.caption("离线审核仅导出综述。修改正文后需重新审核。")
        labels = {"pending": "待审核", "approved": "已批准", "rejected": "已拒绝"}
        edits = {}
        for n, draft in enumerate(task.drafts, 1):
            with st.container(border=True):
                title = "摘要" if draft.kind == "summary" else "综述"
                source = {"mock": "模拟", "manual": "手写", "live": "Qwen 真实生成"}[draft.origin]
                st.caption(f"{title} {n}　·　{source}　·　{labels[draft.status]}　·　v{draft.version}")
                stale = any(evidence[i].paper_version != papers[evidence[i].paper_id].version
                            for i in draft.evidence_ids)
                if stale:
                    st.warning("此观点引用了旧版本，请重新取证。")
                edits[draft.draft_id] = st.text_area(
                    f"观点 {n}", value=draft.claim, disabled=stale,
                    key=f"{key}:{draft.draft_id}:{draft.version}")
                for i in draft.evidence_ids:
                    with st.expander(label(i)):
                        st.caption(i)
                        st.text(evidence[i].text)
        dirty = any(edits[d.draft_id].strip() != d.claim for d in task.drafts)
        if st.button("保存修改", disabled=not dirty, key=f"{key}:edit:{task.revision}"):
            try:
                db.save_task(save_changes(task, edits))
                saved("已保存修改，相关观点需重新审核。")
            except (ValueError, RuntimeError) as exc:
                st.error(str(exc))
        if dirty:
            st.caption("请先保存修改，再下载或切换任务。")
        st.download_button("下载草稿与证据（JSON）", json.dumps(asdict(task), ensure_ascii=False, indent=2),
                           file_name=f"{task_id[:8]}-{task.mode}.json", mime="application/json", disabled=dirty)
