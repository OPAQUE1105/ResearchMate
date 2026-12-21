"""读取 B 保存的证据，按 A 的任务版本保存生成结果与编辑。"""
import json
from dataclasses import asdict, replace
from hashlib import sha256

from core import claims, database as db, onboarding, rehearsal, rehearsal_ui
from core.navigation import navigate, review_button
from core.models import Task
from literature import annotations, reading, reading_ui, notes_ui
from literature.evidence import distinct_evidence, resolve_evidence
from generation import live_ui, live
from review import approval, check_ui, page as review_page
from literature.page import _selection as _pdf_selection, annotation_search_results
from generation.prompts import COMPARISON, build_request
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
            draft = replace(draft, claim=text, version=draft.version + 1, status="pending", checks=())
        drafts.append(draft)
    if not changed:
        return task
    approvals = [a for a in task.approvals if a.draft_id and a.draft_id not in changed]
    return replace(task, drafts=drafts, approvals=approvals)


def _save_generated(task, request, *, revision_of=None, english_only=False, writing_context=None, omitted=None):
    # 真实请求在消费授权时核对最新任务、原文和文件，模拟路径没有授权步骤。
    if request.mode == "mock":
        for ref in request.evidence_ids:
            resolve_evidence(task, ref)
    result = generate(request)
    if request.mode == "live":
        # 授权事务已递增 revision，不能再使用发送前的快照保存。
        task = db.load_task(task.task_id)
        try:
            live_ui.record(request, result)
        except OSError:
            pass  # 用量记录写入失败不影响保存草稿。
    drafts = ([parse_summary(task, request, result)] if request.kind == "summary"
              else parse_synthesis(task, request, result,
                                   omitted=omitted if revision_of is None and request.mode == "live" else None))
    if request.writing_intent:
        # 多条返回共用编辑框，仍保留各自的证据分配。
        refs = tuple(dict.fromkeys(ref for draft in drafts for ref in draft.evidence_ids))
        paragraph = replace(drafts[0], claim="\n".join(d.claim for d in drafts),
                            english="\n".join(d.english for d in drafts), evidence_ids=refs,
                            required_papers=request.required_papers)
        if len(drafts) > 1:
            paragraph = replace(paragraph, checks=tuple(c for d in drafts for c in claims.split_checks(d)))
        if revision_of is not None:
            current = next((d for d in task.drafts if d.draft_id == revision_of.draft_id), None)
            if current != revision_of:
                raise RuntimeError("草稿已在其他窗口修改，请重新打开。")
            if english_only:
                # Translate the recorded paragraph without rewriting its Chinese or citation history.
                translated = replace(current, english=paragraph.english, version=current.version + 1,
                                     status="pending", checks=())
                previous = [p for p in current.checks if p.text]
                points = claims.split_checks(translated)
                if previous and len(previous) == len(points):
                    translated = replace(translated, checks=tuple(
                        replace(p, evidence_ids=old.evidence_ids) for p, old in zip(points, previous)))
                paragraph = translated
            else:
                paragraph = replace(paragraph, draft_id=current.draft_id, version=current.version + 1)
            return db.save_task(replace(task,
                drafts=[paragraph if d.draft_id == current.draft_id else d for d in task.drafts],
                approvals=[a for a in task.approvals if a.draft_id not in (None, current.draft_id)]),
                context=(current.draft_id, *writing_context) if writing_context is not None else None)
        drafts = [paragraph]
    return db.save_task(replace(task, drafts=[*task.drafts, *drafts]),
                        context=(drafts[0].draft_id, *writing_context) if writing_context is not None else None)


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


_NEW_PARAGRAPH = "__new_paragraph__"


def _reset_paragraph(st, key):
    for suffix in (":intent", ":intent-memory", ":search", ":search:q", ":selected",
                   ":sync-refs", ":source", ":notice", ":compare", ":context"):
        st.session_state.pop(key + suffix, None)
    for entry in list(st.session_state):
        if isinstance(entry, str) and entry.startswith((key + ":manual:", key + ":draft-choice:")):
            st.session_state.pop(entry, None)
    st.session_state[key + ":active-draft"] = None


def _writing_intent(st, key, *, editing):
    header, new_chat = st.columns([3, 1.5])
    if not editing:
        header.subheader("写作意图")
    new_chat.button("新建对话", icon=":material/add:", width="stretch",
                    on_click=_reset_paragraph, args=(st, key))
    if editing:
        return st.session_state.get(key + ":intent-memory", "")
    intent_key = key + ":intent"
    memory_key = key + ":intent-memory"
    if intent_key not in st.session_state:
        st.session_state[intent_key] = st.session_state.get(memory_key, "")
    intent = st.text_area("这次想写什么？", key=intent_key, height=125, max_chars=4000,
                          on_change=lambda: st.session_state.update({memory_key: st.session_state[intent_key]}),
                          placeholder="例如：根据所选证据写一段方法说明、报告实验结果，或者解释一个局限。")
    return intent


def _evidence_workspace(st, task, key, current, evidence, papers, label, *, intent, ai):
    st.subheader("查找证据")
    if not current:
        st.info("请先保存论文原文作为写作证据。")
        st.button("整理文献", type="primary", on_click=navigate, args=("文献库",))
        if not task.papers:
            return

    if ai:
        st.button("使用写作意图作为搜索词", icon=":material/auto_awesome:", disabled=not intent.strip(),
                  on_click=lambda: st.session_state.update({key + ":search:q": intent.strip()[:500]}))
    notes = annotations.evidence_notes(task)
    query, terms = reading_ui.search_box(task, key + ":search",
                                       placeholder="搜索论文、原文或我的备注",
                                       label="搜索证据", initial=intent.strip()[:500])
    selection_key = key + ":selected"
    selected = set(st.session_state.get(selection_key, [])) & set(current)

    scores = {i: reading.rank(papers[evidence[i].paper_id].title + " " + evidence[i].text
                              + " " + notes.get((task.task_id, i), ""), terms)
              for i in current} if query else {}
    results = [i for i in current if not query or scores[i]]
    if query:
        results.sort(key=lambda i: -scores[i])
    visible = [i for i in results if i not in selected]
    if not visible:
        st.caption("没有其他可添加的匹配证据。")
    with st.container(height=280, border=True) if visible else st.container():
        for ref in visible:
            st.caption(label(ref))
            st.text(evidence[ref].text)
            add, source = st.columns(2)
            add.button("加入本段引用", key=f"{key}:add:{ref}",
                       on_click=_set_reference, args=(st, key, ref, True))
            with source:
                _source_button(st, key, ref, evidence, papers, "selection")
            notes_ui.editor(task.task_id, ref, notes, surface="writing")
            st.divider()
    if query:
        _, ordinary = annotations.search_index(task)
        hits = [m for m in ordinary if reading.rank(" ".join((papers[m.paper_id].title, m.text, m.note)), terms)]
        annotation_search_results(task, hits, surface="writing")


def _set_reference(st, key, ref, include):
    selection_key = key + ":selected"
    chosen = list(st.session_state.get(selection_key, []))
    if include and ref not in chosen:
        chosen.append(ref)
    elif not include:
        chosen = [item for item in chosen if item != ref]
    st.session_state[selection_key] = chosen


def _reference_list(st, task, key, refs, evidence, papers, label):
    st.subheader("本段引用")
    if not refs:
        st.caption("从左边找到原文，再点「加入本段引用」。")
        return
    notes = annotations.evidence_notes(task)
    with st.container(height=280, border=True, key="writing-reference-list"):
        for ref in refs:
            with st.container(border=True):
                st.caption(label(ref))
                st.text(evidence[ref].text)
                source, remove = st.columns(2)
                with source:
                    _source_button(st, key, ref, evidence, papers, "cited")
                remove.button("移除引用", key=f"{key}:remove:{ref}",
                              on_click=_set_reference, args=(st, key, ref, False))
                notes_ui.editor(task.task_id, ref, notes, surface="writing")


def _generate_workspace(st, task, key, ids, intent, saved):
    try:
        compare = st.checkbox("跨篇比较（覆盖全部所选论文）", key=key + ":compare")
        context = st.checkbox("附加相关背景", key=key + ":context")
        start = st.button("生成草稿", type="primary", width="stretch",
                          disabled=not ids, key=key + ":generate")
        st.caption("点击后发送写作意图和所选摘录；仅在勾选时附加相关背景。")
        if start and not intent.strip():
            st.info("先填一句这段想写什么。")
            return
        goal = (COMPARISON if compare else "") + intent.strip()
        request = live_ui.writing_request(task, "write", ids, goal, start, "生成草稿",
                                          include_context=context)
        if request:
            omitted = []
            with st.spinner("正在根据论文撰写…"):
                updated = _save_generated(task, request, writing_context=(goal, []), omitted=omitted)
            result = updated.drafts[-1]
            st.session_state[key + ":active-draft"] = result.draft_id
            st.session_state[key + ":sync-refs"] = result.evidence_ids
            saved(f"已保存有引用的部分；{len(omitted)} 条无引用观点未写入。请逐条核对原文。"
                  if omitted else "草稿已生成，请逐条核对原文。")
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
        st.caption("从左边的搜索结果加入引用。")
    if st.button("保存为待审核段落", disabled=not (text.strip() and ids), type="primary",
                 key=key + ":save-manual"):
        try:
            updated = live_ui.manual(task, text, ids)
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


def _history_picker(st, task, key, evidence):
    active = st.session_state.get(key + ":active-draft")
    options = {d.draft_id: d for d in task.drafts}
    labels = {ref: f"{number}. {' '.join(draft.claim.split())[:65]}"
              for number, (ref, draft) in enumerate(options.items(), 1)}
    catalog = sha256(repr(tuple(labels.items())).encode()).hexdigest()[:16]
    # Recreate the browser widget when its formatted options change, while
    # restoring the selected draft by ID rather than by the old display label.
    choice_key = f"{key}:draft-choice:{catalog}"

    def open_saved():
        ref = st.session_state.get(choice_key)
        if ref in (None, _NEW_PARAGRAPH, "新段落（空白）"):
            _reset_paragraph(st, key)
            return
        if ref not in options:
            # An older open tab can submit the display label instead of the ID.
            # Recover only if it unambiguously matches a currently saved paragraph.
            matches = [draft_id for draft_id, draft in options.items()
                       if ref in (labels[draft_id], draft.claim[:65])]
            if len(matches) != 1:
                current = st.session_state.get(key + ":active-draft")
                st.session_state[choice_key] = current if current in options else _NEW_PARAGRAPH
                return
            ref = matches[0]
            st.session_state[choice_key] = ref
        draft = options[ref]
        st.session_state[key + ":active-draft"] = ref
        selected = [eid for eid in draft.evidence_ids if eid in evidence]
        st.session_state[key + ":selected"] = selected
        original = db.writing_context(task.task_id, ref)[0] or st.session_state.get(f"{key}:original-intent:{ref}", "")
        st.session_state[key + ":intent-memory"] = original
        st.session_state[key + ":intent"] = original

    if options:
        choices = [_NEW_PARAGRAPH, *options]
        wanted = active if active in options else _NEW_PARAGRAPH
        if choice_key not in st.session_state or st.session_state[choice_key] not in choices:
            st.session_state[choice_key] = wanted
        st.selectbox("历史草稿", choices,
                     format_func=lambda ref: labels.get(ref, "新段落（空白）" if ref == _NEW_PARAGRAPH else str(ref)),
                     key=choice_key, on_change=open_saved)


def _previous_requests(st, task_id, key, draft_id):
    _, persisted = db.writing_context(task_id, draft_id)
    return (persisted or st.session_state.get(f"{key}:conversation:{draft_id}", []))[-8:]


def _paragraph_workspace(st, task, key, evidence, papers, saved, *, ai):
    active = st.session_state.get(key + ":active-draft")
    options = {d.draft_id: d for d in task.drafts}
    if active not in options:
        return
    st.subheader("当前段落")
    selected_refs = _selected_evidence(st, key, evidence, papers)
    draft = options[active]
    status = {"pending": "待确认", "approved": "已确认", "rejected": "不采用"}[draft.status]
    valid_refs = tuple(ref for ref, item in evidence.items()
                       if item.paper_id in papers and item.paper_version == papers[item.paper_id].version)
    stale = not draft.evidence_ids or any(ref not in valid_refs for ref in draft.evidence_ids)
    refs = selected_refs
    editor_key = f"{key}:{draft.draft_id}:{draft.version}"
    with st.container(border=True):
        st.caption(f"{status} · v{draft.version}")
        revision_controls = st.container() if ai else None
        text = st.text_area("中文", value=draft.claim, height=190, key=editor_key)
        english = st.text_area("English", value=draft.english, height=190, key=editor_key + ":en",
                               placeholder=("这份草稿尚无英文，可手动填写或补生成英文。"
                                            if ai else "在这里填写英文；也可切换到 AI 写补生成。"))
        if revision_controls is not None:
            with revision_controls:
                _revise_paragraph(st, task, key, draft, text, english, selected_refs, saved)
        if stale:
            st.warning("部分原文来源版本已变化，请重新选择证据。")
        changed = ((text.strip(), english.strip()) != (draft.claim, draft.english)
                   or set(refs) != set(draft.evidence_ids))
        if ai and not draft.english:
            st.caption("补生成只向 AI 发送已保存的中文和本段引用，不发送论文全文。"
                       "改过引用时请先保存。")
            translate = st.button("补生成英文", key=f"{key}:complete-en:{draft.draft_id}",
                                  disabled=stale or changed or not draft.evidence_ids)
            instruction = ("只为以下已保存的中文段落补写对应的一段英文。忠实翻译，不增加、删改或推断事实，"
                           "保留原有引用的语义。JSON 的 claim 填原中文，english 填完整英文段落。原文："
                           + json.dumps(draft.claim, ensure_ascii=False))
            try:
                if not changed and not stale:
                    request = live_ui.writing_request(task, "translate", draft.evidence_ids, instruction,
                                                      translate, "补生成英文", draft=draft)
                    if request:
                        with st.spinner("正在补生成英文…"):
                            _save_generated(task, request, revision_of=draft, english_only=True)
                        saved("英文段落已补生成，草稿需重新审核。")
            except (ValueError, RuntimeError, PermissionError) as error:
                st.warning(str(error))
        if changed:
            st.warning("还有未保存的修改；保存后需要重新确认。")
        save_col, confirm_col = st.columns(2)
        if save_col.button("保存修改", disabled=not changed, key=editor_key + ":save"):
            try:
                claim, en = text.strip(), english.strip()
                if not claim or (draft.english and not en):
                    raise ValueError("请输入完整段落。")
                if not refs:
                    raise ValueError("请至少选择一条有效证据。")
                changed_task = approval.edit_draft(task, draft.draft_id, claim, refs)
                current = next(d for d in changed_task.drafts if d.draft_id == draft.draft_id)
                replacement = replace(current, english=en, version=draft.version + 1, status="pending", checks=())
                db.save_task(replace(changed_task, drafts=[replacement if d.draft_id == draft.draft_id else d
                                                           for d in changed_task.drafts],
                                     approvals=[a for a in changed_task.approvals
                                                if a.draft_id not in (None, draft.draft_id)]))
                saved("已保存同一段的修改，待确认。")
            except (ValueError, RuntimeError, PermissionError) as error:
                st.error(str(error))
        reviewed, ready = (task, False) if changed or stale else check_ui.panel(st, task, draft, editor_key)
        if confirm_col.button("确认这段", type="primary", key=editor_key + ":confirm",
                              disabled=not ready):
            try:
                db.save_task(approval.review_draft(reviewed, draft.draft_id, approve=True))
                saved("已确认这段，可纳入整篇导出。")
            except (ValueError, RuntimeError, PermissionError) as error:
                st.error(str(error))
        review_page.draft_download(st, task, draft, disabled=changed or stale, key=editor_key)
        if st.button("不采用本段", key=editor_key + ":reject", disabled=changed or draft.status == "rejected"):
            db.save_task(approval.review_draft(task, draft.draft_id, approve=False))
            saved("本段保留在历史中，不纳入整篇导出。")



def _revise_paragraph(st, task, key, draft, text, english, selected_refs, saved):
    history_key = f"{key}:conversation:{draft.draft_id}"
    history = _previous_requests(st, task.task_id, key, draft.draft_id)
    request_key = f"{key}:revision-request:{draft.draft_id}:{draft.version}"
    # A fresh widget identity clears the browser-side form after a successful
    # revision. Keep the identity on failure so the typed request is retained.
    prompt = st.text_area("修改要求", key=request_key, max_chars=2000, height=90,
                          placeholder="例如：缩短到 200 字，突出方法差异").strip()
    context = st.checkbox("附加相关背景", key=request_key + ":context")
    history = history[-7:]
    share_history = bool(history) and st.checkbox("附加之前的修改要求", key=request_key + ":history")
    submitted = st.button("修改这段", type="primary", disabled=not selected_refs, key=request_key + ":preview")
    if not selected_refs:
        st.caption("先加入一条有效引用，再发送修改要求。")
    st.caption("点击后发送原写作意图、当前中英文、修改要求和所选证据。")
    if history:
        with st.expander("之前的修改要求"):
            for message in history:
                st.write(message)
    if submitted and not prompt:
        st.info("先输入你想怎么修改。")
        return
    original_intent = db.writing_context(task.task_id, draft.draft_id)[0] or st.session_state.get(key + ":intent-memory", "")
    prior = f"此前修改要求：{json.dumps(history, ensure_ascii=False)}。" if share_history else ""
    instruction = ((COMPARISON if draft.required_papers else "") +
                   "直接在同一段已有草稿上应用最新修改要求，不另起段落。保留未要求修改的内容和已有依据。"
                   f"原写作意图：{original_intent}。{prior}当前中文草稿：{text}。当前英文草稿：{english}。最新修改要求：{prompt}")
    try:
        request = live_ui.writing_request(task, "revise", selected_refs, instruction, submitted,
                                          "修改段落", draft=draft, include_context=context)
        if request:
            with st.spinner("正在调整草稿…"):
                updated = _save_generated(task, request, revision_of=draft,
                                          writing_context=(original_intent, [*history, prompt]))
            st.session_state[history_key] = [*history, prompt]
            revised = next(d for d in updated.drafts if d.draft_id == draft.draft_id)
            st.session_state[key + ":sync-refs"] = revised.evidence_ids
            saved(f"已更新同一段草稿（v{revised.version}）。")
    except (ValueError, RuntimeError, PermissionError, KeyError, OSError) as error:
        st.warning(f"这次修改没有保存。原段落和你的修改要求已保留，未自动重发。{error}")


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
            st.warning("部分确认缺少逐条核对或原文已更新，请重新核对。")
    if real:
        st.caption("AI 根据写作意图和本段引用辅助撰写。")
        live_ui.show_pending_requests(task)  # 可撤销其他会话遗留的请求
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

    if real:
        st.session_state.setdefault(key + ":active-draft", None)
        if not st.session_state.get(key + ":single-reference-list"):
            st.session_state[key + ":single-reference-list"] = True
            active = st.session_state.get(key + ":active-draft")
            if draft := next((draft for draft in task.drafts if draft.draft_id == active), None):
                st.session_state[key + ":sync-refs"] = draft.evidence_ids
        refs_to_sync = st.session_state.pop(key + ":sync-refs", None)
        if refs_to_sync is not None:
            st.session_state[key + ":selected"] = list(refs_to_sync)
    left, right = st.columns([1, 1.15], gap="medium")
    if real:
        with right:
            _history_picker(st, task, key, evidence)
            method = st.radio("撰写方式", ["AI 写", "自己写"], horizontal=True, key=key + ":method")
            ai = method == "AI 写"
            editing = st.session_state.get(key + ":active-draft") in {d.draft_id for d in task.drafts}
            intent = _writing_intent(st, key, editing=editing) if ai else ""
            writing_actions = st.container()
        with left, st.container(border=True):
            if source_ref := st.session_state.get(key + ":source"):
                _writing_source(st, task, key, source_ref)
            else:
                _evidence_workspace(st, task, key, current, evidence, papers, label, intent=intent, ai=ai)
        ids = _selected_evidence(st, key, evidence, papers)
        # Searching can create a request record and advance the task revision.
        task = db.load_task(task_id)
        with writing_actions:
            if editing:
                _paragraph_workspace(st, task, key, evidence, papers, saved, ai=ai)
            elif ai:
                _generate_workspace(st, task, key, ids, intent, saved)
            else:
                _manual_workspace(st, task, key, ids, saved)
        with right:
            _reference_list(st, task, key, ids, evidence, papers, label)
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
            # 引导用手写完成第一段，单篇模拟生成的只是摘要，不可用于整篇导出。
            guided = onboarding.active(task_id)
            manual_area = st.container() if guided else None
            for i in ids:
                with st.expander(label(i)):
                    st.text(evidence[i].text)
            try:
                operation = "summary" if kind == "单篇摘要" else "synthesis"
                request = build_request(task, operation, ids, model="mock", endpoint="local://mock")
                with st.expander("完整请求预览"):
                    st.json(asdict(request))
                if st.button("模拟生成", type="secondary" if guided else "primary", key=f"{key}:generate:{task.revision}"):
                    updated = _save_generated(task, request)
                    saved(f"已保存 {len(updated.drafts) - len(task.drafts)} 条模拟草稿。")
            except (ValueError, RuntimeError, PermissionError) as exc:
                st.warning(str(exc))

            if ids:
                area = manual_area if guided else st
                with area.expander("手写综述观点", expanded=guided or not multiple):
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
                    if st.button("保存为待审核观点", key=f"{key}:add:{task.revision}",
                                 type="primary" if guided else "secondary"):
                        if text.strip():
                            rehearsal.add_claim(task, text, ids)
                            st.session_state[buffer + ":clear"] = True
                            saved("已保存待审核观点。")
                        else:
                            st.warning("请先填写综述观点。")

    with right:
        st.subheader("写作草稿")
        if not task.drafts:
            st.info("选择证据后，保存的综述观点和模拟生成的草稿会显示在这里。")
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
