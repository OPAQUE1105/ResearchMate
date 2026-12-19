"""读取 B 保存的证据，按 A 的任务版本保存生成结果与编辑。"""
import json
from dataclasses import asdict, replace
from functools import partial

from core import database as db, rehearsal, rehearsal_ui
from core.navigation import navigate, review_button
from core.models import Task
from literature import annotations, reading, reading_ui, notes_ui
from literature.evidence import distinct_evidence, resolve_evidence
from generation import live_ui, live
from review import approval, page as review_page
from literature.page import _selection as _pdf_selection, annotation_search_results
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


def _save_generated(task, request, *, revision_of=None, english_only=False):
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
    if request.writing_intent:
        # User-directed writing is a single editable paragraph with the union of cited evidence.
        refs = tuple(dict.fromkeys(ref for draft in drafts for ref in draft.evidence_ids))
        paragraph = replace(drafts[0], claim=" ".join(d.claim for d in drafts),
                            english=" ".join(d.english for d in drafts), evidence_ids=refs)
        if revision_of is not None:
            current = next((d for d in task.drafts if d.draft_id == revision_of.draft_id), None)
            if current != revision_of:
                raise RuntimeError("草稿已在其他窗口修改，请重新打开。")
            if english_only:
                # Translate the recorded paragraph without rewriting its Chinese or citation history.
                paragraph = replace(current, english=paragraph.english, version=current.version + 1,
                                    status="pending")
            else:
                paragraph = replace(paragraph, draft_id=current.draft_id, version=current.version + 1)
            return db.save_task(replace(task,
                drafts=[paragraph if d.draft_id == current.draft_id else d for d in task.drafts],
                approvals=[a for a in task.approvals if a.draft_id not in (None, current.draft_id)]))
        drafts = [paragraph]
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


def _writing_intent(st, key, current):
    header, new_chat = st.columns([2, 1])
    header.subheader("写作意图")

    def reset_conversation():
        for suffix in (":intent", ":intent-memory", ":search", ":search:q", ":selected", ":only-selected", ":draft-choice"):
            st.session_state.pop(key + suffix, None)
        for ref in current:
            st.session_state.pop(f"{key}:pick:{ref}", None)
        for entry in list(st.session_state):
            if isinstance(entry, str) and entry.startswith(key + ":manual:"):
                st.session_state.pop(entry, None)
        st.session_state[key + ":active-draft"] = None

    new_chat.button("新建对话", icon=":material/add:", width="stretch", on_click=reset_conversation)
    intent_key = key + ":intent"
    memory_key = key + ":intent-memory"
    if intent_key not in st.session_state:
        st.session_state[intent_key] = st.session_state.get(memory_key, "")
    intent = st.text_area("这次想写什么？", key=intent_key, height=125, max_chars=4000,
                          on_change=lambda: st.session_state.update({memory_key: st.session_state[intent_key]}),
                          placeholder="例如：根据所选证据写一段方法说明、报告实验结果，或者解释一个局限。")
    return intent


def _evidence_workspace(st, task, key, current, evidence, papers, label, saved, *, intent, ai):
    st.subheader("选择证据")
    if not current:
        live_ui.discard_preview(task)
        st.info("请先保存论文原文作为写作证据。")
        st.button("整理文献", type="primary", on_click=navigate, args=("文献库",))
        if not task.papers:
            return ()

    if ai:
        st.button("使用写作意图作为搜索词", icon=":material/auto_awesome:", disabled=not intent.strip(),
                  on_click=lambda: st.session_state.update({key + ":search:q": intent.strip()[:500]}))
    notes = db.evidence_notes(task.task_id)
    linked_notes, standalone = annotations.search_index(task)
    query, terms = reading_ui.search_box(task, key + ":search",
                                       placeholder="搜索论文、原文或我的备注",
                                       label="AI 搜索证据" if ai else "搜索证据",
                                       initial=intent.strip()[:500], assist=ai)
    selection_key = key + ":selected"
    selected = set(st.session_state.get(selection_key, [])) & set(current)

    def toggle(ref):
        chosen = set(st.session_state.get(selection_key, []))
        if st.session_state[f"{key}:pick:{ref}"]:
            chosen.add(ref)
        else:
            chosen.discard(ref)
        st.session_state[selection_key] = list(chosen)

    def clear():
        st.session_state[selection_key] = []
        for ref in current:
            st.session_state[f"{key}:pick:{ref}"] = False

    toolbar, clear_col = st.columns([3, 1])
    toolbar.caption(f"已选择 {len(selected)} 条证据 · {len({evidence[i].paper_id for i in selected})} 篇论文")
    clear_col.button("清空", key=f"{key}:clear", disabled=not selected, on_click=clear)
    scores = {i: reading.rank(papers[evidence[i].paper_id].title + " " + evidence[i].text
                              + " " + notes.get((task.task_id, i), "") + " " + linked_notes.get(i, ""), terms)
              for i in current} if query else {}
    results = [i for i in current if not query or scores[i]]
    if query:
        results.sort(key=lambda i: -scores[i])
    show_selected = st.toggle("只看已选证据", key=f"{key}:only-selected")
    visible = [i for i in results if i in selected] if show_selected else results
    if not visible:
        st.caption("暂无匹配证据，可修改搜索条件或返回文献库添加摘录。")
    with st.container(height=280, border=True) if visible else st.container():
        for ref in visible:
            widget = f"{key}:pick:{ref}"
            if widget not in st.session_state:
                st.session_state[widget] = ref in selected
            select, action = st.columns([4, 1.6])
            select.checkbox(label(ref), key=widget, on_change=toggle, args=(ref,))
            with action:
                _source_button(st, key, ref, evidence, papers, "selection")
            st.text(evidence[ref].text)
            notes_ui.editor(task.task_id, ref, notes, surface="writing")
            st.divider()
    if query and not show_selected:
        hits = [(papers[mark.paper_id], mark) for mark in standalone
                if reading.rank(" ".join((papers[mark.paper_id].title, mark.text, mark.note)), terms)]
        if hits:
            st.caption("阅读批注不是写作证据。需要引用时，再打开批注并加入证据库。")
            annotation_search_results(task, hits, surface="writing")
    ids = tuple(i for i in current if i in selected)
    if active := st.session_state.get(key + ":active-draft"):
        st.session_state[f"{key}:conversation-evidence:{active}"] = list(ids)
    return ids


def _generate_workspace(st, task, key, ids, intent, saved):
    try:
        live_ui.discard_preview(task)
        provider = live.provider_label()
        current = st.session_state.get(key + ":active-draft")
        more = "，如继续已有草稿，也会发送该草稿和修改要求" if current else ""
        st.caption(f"点击生成会向 {provider} 发送写作意图、勾选的原文证据和少量相关背景{more}。"
                       "仅勾选的证据可引用，不发送整篇论文。")
        if st.button("生成草稿", type="primary", width="stretch",
                     disabled=not (intent.strip() and ids), key=key + ":generate"):
            with st.spinner("正在根据论文撰写…"):
                active = st.session_state.get(key + ":active-draft")
                draft = next((d for d in task.drafts if d.draft_id == active), None)
                history = st.session_state.get(f"{key}:conversation:{active}", [])
                instruction = intent.strip()
                if draft:
                    instruction += (f"\n当前中文草稿：{draft.claim}\n当前英文草稿：{draft.english}"
                                    f"\n此前修改要求：{json.dumps(history, ensure_ascii=False)}")
                updated = live_ui.submit_writing(task, ids, instruction, _save_generated, draft=draft)
            st.session_state.pop(key + ":draft-choice", None)
            st.session_state[key + ":active-draft"] = draft.draft_id if draft else updated.drafts[-1].draft_id
            active = st.session_state[key + ":active-draft"]
            st.session_state[f"{key}:original-intent:{active}"] = intent.strip()
            saved("草稿已生成。")
    except (ValueError, RuntimeError, PermissionError) as exc:
        st.warning(str(exc))


def _manual_workspace(st, task, key, ids, saved):
    buffer = f"{key}:manual:{ids}"
    widget = buffer + ":input"
    if st.session_state.pop(buffer + ":clear", False):
        st.session_state[buffer] = ""
        st.session_state.pop(widget, None)
    if widget not in st.session_state:
        st.session_state[widget] = st.session_state.get(buffer, "")
    text = st.text_area("段落正文", key=widget, height=185, disabled=not ids,
                        on_change=lambda: st.session_state.update({buffer: st.session_state[widget]}),
                        placeholder="在这里写背景、方法、结果、讨论，或其他你需要的段落。")
    if not ids:
        st.caption("在左侧勾选要与此观点一起保存的证据。")
    if st.button("保存为待审核段落", disabled=not (text.strip() and ids), type="primary",
                 key=key + ":save-manual"):
        try:
            updated = live_ui.manual(task, text, ids)
            st.session_state.pop(key + ":draft-choice", None)
            st.session_state[key + ":active-draft"] = updated.drafts[-1].draft_id
            st.session_state[buffer + ":clear"] = True
            saved("已保存待审核段落。")
        except (ValueError, RuntimeError) as exc:
            st.warning(str(exc))


def _selected_evidence(st, key, evidence, papers):
    selected = set(st.session_state.get(key + ":selected", []))
    return tuple(ref for ref, item in evidence.items()
                 if ref in selected and item.paper_id in papers
                 and item.paper_version == papers[item.paper_id].version)


def _source_button(st, key, ref, evidence, papers, where):
    item = evidence.get(ref)
    paper = papers.get(item.paper_id) if item else None
    if not paper or item.paper_version != paper.version:
        return
    label = "定位原文" if item.page and paper.pdf_path else "查看摘要"
    def locate():
        st.session_state[key + ":source"] = ref
        st.session_state[key + ":source-jump"] = st.session_state.get(key + ":source-jump", 0) + 1
    st.button(label, key=f"{key}:locate:{where}:{ref}", on_click=locate)


def _writing_source(st, task, key, ref):
    with st.container(key="rm-pdf-workspace"):
        header, close = st.columns([3, 1.5])
        header.subheader("原文对照")
        close.button("返回证据列表", key=key + ":source-close",
                     on_click=lambda: st.session_state.pop(key + ":source", None))
        try:
            paper, item = resolve_evidence(task, ref)
        except (KeyError, ValueError, OSError) as exc:
            st.warning(f"暂时无法定位原文：{exc}")
            return
        if item.page is not None:
            st.caption(f"{paper.title} · 第 {item.page} 页")
            _pdf_selection(key="rm-writing-selection", height=0)
        review_page.show_pdf(st, task.task_id, (ref, paper, item, st.session_state[key + ":source-jump"]))


def _pending_evidence(st, key, ids, label, evidence, papers, *, ai):
    if not ids:
        return
    with st.expander(f"已选但未引用（{len(ids)} 条）", expanded=True):
        st.caption("这些证据尚未用于当前草稿；下次生成或发送修改要求时会一并考虑。"
                   if ai else "这些证据尚未用于当前草稿，可以随你新写的观点一并保存。")
        for ref in ids:
            st.caption(label(ref))
            _source_button(st, key, ref, evidence, papers, "pending")
            st.text(evidence[ref].text)


def _paragraph_workspace(st, task, key, label, evidence, papers, saved, *, ai):
    st.subheader("当前段落")
    active = st.session_state.get(key + ":active-draft")
    options = {d.draft_id: d for d in task.drafts}
    if key + ":active-draft" not in st.session_state:
        active = task.drafts[-1].draft_id if task.drafts else None
        st.session_state[key + ":active-draft"] = active

    choice_key = key + ":draft-choice"
    labels = {ref: f"{number}. {' '.join(draft.claim.split())[:65]}"
              for number, (ref, draft) in enumerate(options.items(), 1)}

    def open_saved():
        ref = st.session_state.get(choice_key)
        if ref is None:
            return
        if ref not in options:
            # An older open tab can submit the display label instead of the ID.
            # Recover only if it unambiguously matches a currently saved paragraph.
            matches = [draft_id for draft_id, draft in options.items()
                       if ref in (labels[draft_id], draft.claim[:65])]
            if len(matches) != 1:
                current = st.session_state.get(key + ":active-draft")
                st.session_state[choice_key] = current if current in options else None
                return
            ref = matches[0]
            st.session_state[choice_key] = ref
        draft = options[ref]
        st.session_state[key + ":active-draft"] = ref
        refs = st.session_state.get(f"{key}:conversation-evidence:{ref}", draft.evidence_ids)
        selected = list(dict.fromkeys(eid for eid in refs if eid in evidence))
        st.session_state[key + ":selected"] = selected
        original = st.session_state.get(f"{key}:original-intent:{ref}", "")
        st.session_state[key + ":intent-memory"] = original
        st.session_state[key + ":intent"] = original
        for eid in evidence:
            st.session_state[f"{key}:pick:{eid}"] = eid in selected

    if options:
        if st.session_state.get(choice_key) is not None and st.session_state[choice_key] not in options:
            st.session_state[choice_key] = active if active in options else None
        choices = [None, *options]
        st.selectbox("切换段落", choices, index=choices.index(active) if active in choices else 0,
                     format_func=lambda ref: labels.get(ref, "选择历史草稿" if ref is None else str(ref)),
                     key=choice_key, on_change=open_saved)
    selected_refs = _selected_evidence(st, key, evidence, papers)
    if active not in options:
        st.info("填写写作意图并选择证据，生成的段落将在这里显示。"
                if ai else "你保存的段落会显示在这里。")
        _pending_evidence(st, key, selected_refs, label, evidence, papers, ai=ai)
        return
    draft = options[active]
    status = {"pending": "待确认", "approved": "已确认", "rejected": "不采用"}[draft.status]
    valid_refs = tuple(ref for ref, item in evidence.items()
                       if item.paper_id in papers and item.paper_version == papers[item.paper_id].version)
    stale = not draft.evidence_ids or any(ref not in valid_refs for ref in draft.evidence_ids)
    pending_refs = tuple(ref for ref in selected_refs if ref not in draft.evidence_ids)
    editor_key = f"{key}:{draft.draft_id}:{draft.version}"
    with st.container(border=True):
        st.caption(f"{status} · v{draft.version}")
        text = st.text_area("中文", value=draft.claim, height=190, key=editor_key)
        english = st.text_area("English", value=draft.english, height=190, key=editor_key + ":en",
                               placeholder=("这份草稿尚无英文，可手动填写或补生成英文。"
                                            if ai else "在这里填写英文；也可切换到 AI 写补生成。"))
        with st.expander(f"已引用（{len(draft.evidence_ids)} 条）", expanded=stale):
            if stale:
                st.warning("有证据已经失效，请重选后保存，再确认这段。")
            for ref in draft.evidence_ids:
                if ref not in evidence or evidence[ref].paper_id not in papers:
                    st.caption("此条证据已不可用。")
                    continue
                st.caption(label(ref))
                _source_button(st, key, ref, evidence, papers, "cited")
                st.text(evidence[ref].text)
            current = [ref for ref in draft.evidence_ids if ref in valid_refs]
            refs = tuple(st.multiselect("调整本段引用", valid_refs, default=current, format_func=label,
                                        key=editor_key + ":refs"))
        changed = (text.strip(), english.strip(), refs) != (draft.claim, draft.english, draft.evidence_ids)
        if ai and not draft.english:
            st.caption(f"补生成只向 {live.provider_label()} 发送已保存的中文和原已引用的证据，"
                       "不发送论文全文。新选证据需通过生成或对话修改加入。")
            if st.button("补生成英文", key=f"{key}:complete-en:{draft.draft_id}",
                         disabled=stale or changed or not draft.evidence_ids):
                instruction = ("只为以下已保存的中文段落补写对应的一段英文。忠实翻译，不增加、删改或推断事实，"
                               "保留原有引用的语义。JSON 的 claim 填原中文，english 填完整英文段落。原文："
                               + json.dumps(draft.claim, ensure_ascii=False))
                try:
                    with st.spinner("正在补生成英文…"):
                        live_ui.submit_writing(task, draft.evidence_ids, instruction,
                                               partial(_save_generated, english_only=True), draft=draft,
                                               include_context=False)
                    saved("英文段落已补生成，草稿需重新审核。")
                except (ValueError, RuntimeError, PermissionError) as error:
                    st.warning(str(error))
        _pending_evidence(st, key, pending_refs, label, evidence, papers, ai=ai)
        if changed:
            st.warning("还有未保存的修改；保存后需要重新确认。")
        save_col, confirm_col, download_col = st.columns(3)
        if save_col.button("保存修改", disabled=not changed, key=editor_key + ":save"):
            try:
                claim, en = text.strip(), english.strip()
                if not claim or (draft.english and not en):
                    raise ValueError("请输入完整段落。")
                if not refs:
                    raise ValueError("请至少选择一条有效证据。")
                changed_task = approval.edit_draft(task, draft.draft_id, claim, refs)
                current = next(d for d in changed_task.drafts if d.draft_id == draft.draft_id)
                replacement = replace(current, english=en, version=draft.version + 1, status="pending")
                db.save_task(replace(changed_task, drafts=[replacement if d.draft_id == draft.draft_id else d
                                                           for d in changed_task.drafts],
                                     approvals=[a for a in changed_task.approvals
                                                if a.draft_id not in (None, draft.draft_id)]))
                saved("已保存同一段的修改，待确认。")
            except (ValueError, RuntimeError, PermissionError) as error:
                st.error(str(error))
        if confirm_col.button("确认这段", type="primary", key=editor_key + ":confirm",
                              disabled=changed or stale or draft.status == "approved"):
            try:
                db.save_task(approval.review_draft(task, draft.draft_id, approve=True))
                saved("已确认这段，可纳入整篇导出。")
            except (ValueError, RuntimeError, PermissionError) as error:
                st.error(str(error))
        with download_col:
            review_page.draft_download(st, task, draft, disabled=changed or stale, key=editor_key)
        if st.button("不采用本段", key=editor_key + ":reject", disabled=changed or draft.status == "rejected"):
            db.save_task(approval.review_draft(task, draft.draft_id, approve=False))
            saved("本段保留在历史中，不纳入整篇导出。")
    if stale:
        st.warning("部分原文来源版本已变化，请重新选择证据。")
        return
    if not ai:
        return
    st.subheader("继续对话调整")
    history_key = f"{key}:conversation:{draft.draft_id}"
    history = st.session_state.get(history_key, [])
    for message in history:
        with st.chat_message("user"):
            st.write(message)
        with st.chat_message("assistant"):
            st.caption("已更新上方草稿")
    st.caption(f"发送修改要求时，{live.provider_label()} 会收到当前草稿、修改要求、勾选证据和少量相关背景；不发送整篇论文。")
    prompt = st.chat_input("例如：缩短到 200 字，突出方法差异", key=f"{key}:chat:{draft.draft_id}", max_chars=2000)
    if prompt:
        refs = selected_refs
        original_intent = st.session_state.get(key + ":intent-memory", "")
        instruction = ("延续以下写作任务，根据最新修改要求重写当前完整段落，只输出修改后的段落。"
                       f"原写作意图：{original_intent}；此前修改要求：{json.dumps(history, ensure_ascii=False)}；"
                       f"当前中文草稿：{text}；当前英文草稿：{english}；最新修改要求：{prompt}")
        try:
            if not refs:
                raise ValueError("请在左侧选择至少一条证据。")
            with st.spinner("正在调整草稿…"):
                updated = live_ui.submit_writing(task, refs, instruction, _save_generated, draft=draft)
            st.session_state[history_key] = [*history, prompt]
            saved("草稿已更新。")
        except (ValueError, RuntimeError, PermissionError) as error:
            st.warning(str(error))



def render(task_id: str) -> None:
    import streamlit as st

    task = db.load_task(task_id)
    key = f"writing:{task_id}"
    st.title("写作")
    st.caption(f"{task.name}　·　{len(task.evidence)} 条证据　·　{len(task.drafts)} 条草稿")
    real = task.mode == "live"
    stages = ({"write": "编辑与确认", "export": "整篇导出"} if real
              else {"write": "写作", "review": "审核"})
    stage_key = key + ":view"
    if st.session_state.get(stage_key) not in stages:
        st.session_state[stage_key] = "write"
    view = st.segmented_control("写作流程", list(stages), format_func=stages.get,
                                required=True, key=stage_key, label_visibility="collapsed")
    if view == "export":
        review_page.render(task_id)
        return
    if view == "review":
        rehearsal_ui.review(task_id)
        return
    if real:
        refreshed = approval.invalidate_stale(task)
        if refreshed != task:
            task = db.save_task(refreshed)
            st.warning("部分确认因原文更新已失效，请重新核对。")
    if real:
        st.caption(f"{live.provider_label()} · 根据写作意图和选定原文辅助撰写。")
        if st.session_state.pop(key + ":usage_error", False):
            st.warning("本次用量记录写入失败，请查阅模型服务控制台。")
        live_ui.show_metrics(task)
    else:
        st.caption("本地模拟，仅按已收录的原文匹配预写内容。其他摘录可手写观点，不会发送给模型。")
    if message := st.session_state.pop(key + ":notice", None):
        st.success(message)

    papers = {p.paper_id: p for p in task.papers}
    evidence = {e.evidence_id: e for e in task.evidence}
    current = [e.evidence_id for e in distinct_evidence(task.evidence)
               if papers[e.paper_id].version == e.paper_version]

    numbers = {ref: n for n, ref in enumerate(evidence, 1)}

    def label(i):
        e = evidence[i]
        location = f"第 {e.page} 页" if e.page else "摘要"
        return f"{location} · {papers[e.paper_id].title} · 摘录 {numbers[i]}"

    def saved(message):
        st.session_state[key + ":notice"] = message
        st.rerun()

    if real and key + ":active-draft" not in st.session_state and task.drafts:
        st.session_state[key + ":active-draft"] = task.drafts[-1].draft_id
        st.session_state[key + ":selected"] = list(task.drafts[-1].evidence_ids)
    left, right = st.columns([1, 1.15], gap="medium")
    if real:
        with right:
            method = st.radio("撰写方式", ["AI 写", "自己写"], horizontal=True, key=key + ":method")
            ai = method == "AI 写"
            intent = _writing_intent(st, key, current) if ai else ""
        with left, st.container(border=True):
            if source_ref := st.session_state.get(key + ":source"):
                _writing_source(st, task, key, source_ref)
                ids = _selected_evidence(st, key, evidence, papers)
            else:
                ids = _evidence_workspace(st, task, key, current, evidence, papers, label, saved,
                                          intent=intent, ai=ai)
        # Searching can create a request record and advance the task revision.
        task = db.load_task(task_id)
        with right:
            if ai:
                _generate_workspace(st, task, key, ids, intent, saved)
            else:
                _manual_workspace(st, task, key, ids, saved)
            _paragraph_workspace(st, task, key, label, evidence, papers, saved, ai=ai)
        return

    with left, st.container(border=True):
        if not current:
            st.info("请先从论文中保存一段原文作为证据。")
            st.button("整理文献", type="primary", on_click=navigate, args=("文献库",))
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
                request = build_request(task, operation, ids, model="mock", endpoint="local://mock")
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
                            rehearsal.add_claim(task, text, ids)
                            st.session_state[buffer + ":clear"] = True
                            saved("已保存待审核观点。")
                        else:
                            st.warning("请先填写综述观点。")

    with right:
        st.subheader("写作草稿")
        if not task.drafts:
            st.info("输入写作意图并选择相关证据，生成的段落将在这里显示。")
            return
        st.caption("离线审核仅导出综述。修改正文后需重新审核。")
        labels = {"pending": "待审核", "approved": "已批准", "rejected": "已拒绝"}
        edits = {}
        for n, draft in enumerate(task.drafts, 1):
            with st.container(border=True):
                title = "摘要" if draft.kind == "summary" else "段落"
                source = {"mock": "模拟", "manual": "手写", "live": "模型真实生成"}[draft.origin]
                st.caption(f"{title} {n}　·　{source}　·　{labels[draft.status]}　·　v{draft.version}")
                stale = any(evidence[i].paper_version != papers[evidence[i].paper_id].version
                            for i in draft.evidence_ids)
                if stale:
                    st.warning("此观点引用了旧版本，请重新取证。")
                edits[draft.draft_id] = st.text_area(
                    f"观点 {n}", value=draft.claim, disabled=stale,
                    height=145, key=f"{key}:{draft.draft_id}:{draft.version}")
                for i in draft.evidence_ids:
                    with st.expander(label(i)):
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
        review_button(disabled=dirty, primary=not dirty)
        st.download_button("下载草稿与证据（JSON）", json.dumps(asdict(task), ensure_ascii=False, indent=2),
                           file_name=f"{task_id[:8]}-{task.mode}.json", mime="application/json", disabled=dirty)
