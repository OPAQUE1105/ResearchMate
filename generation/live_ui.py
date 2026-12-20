"""真实写作的预览、单次授权与调用记录。"""
from dataclasses import replace
import json
from tempfile import TemporaryDirectory
from pathlib import Path
from uuid import uuid4

from core import database as db
from core.config import load_settings
from core.models import Draft
from generation import consent, live
from generation.prompts import build_request
from generation.qwen_client import sample_task
from literature.evidence import resolve_evidence


def import_sources(task):
    if task.mode != "live" or task.papers or task.evidence or task.drafts:
        raise ValueError("请从空白真实任务载入。")
    sample = sample_task()
    papers = {p.paper_id: replace(p, paper_id=uuid4().hex) for p in sample.papers}
    items = [replace(e, evidence_id=uuid4().hex, paper_id=papers[e.paper_id].paper_id)
             for e in sample.evidence]
    updated = replace(task, papers=list(papers.values()), evidence=items)
    for e in items:
        resolve_evidence(updated, e.evidence_id)
    return db.save_task(updated)


def manual(task, text, ids):
    if not ids or not text.strip():
        raise ValueError("请选择证据并填写观点。")
    for ref in ids:
        resolve_evidence(task, ref)
    draft = Draft(uuid4().hex, 1, text.strip(), ids, origin="manual")
    return db.save_task(replace(task, drafts=[*task.drafts, draft]))


_PREVIEW = "pending-model-request"


def discard_preview():
    import streamlit as st

    preview = st.session_state.pop(_PREVIEW, None)
    if preview:
        req = preview[2]
        try:
            consent.revoke_consent(req.task_id, req.request_id)
        except PermissionError:
            # 其他窗口可能已经撤销或删除了任务。
            pass


def begin_page(task_id, page):
    import streamlit as st

    st.session_state.pop("visible-request", None)
    preview = st.session_state.get(_PREVIEW)
    if preview and (preview[2].task_id != task_id or preview[3] != page):
        discard_preview()
    if page != "模型设置":
        st.session_state.pop("connection-preview", None)


def end_page():
    import streamlit as st

    preview = st.session_state.get(_PREVIEW)
    if preview and st.session_state.get("visible-request") != preview[2].request_id:
        discard_preview()


def request_panel(task, operation, scope, start, factory, purpose):
    """只授权当前可见的预览。完整请求仅存在于本次浏览器会话。"""
    import streamlit as st

    preview = st.session_state.get(_PREVIEW)
    if start:
        discard_preview()
        req = replace(factory(), purpose=purpose)
        consent.preview_request(req)
        st.session_state[_PREVIEW] = (operation, scope, req, st.session_state.get("workspace_page"))
        # 更新页面使用的任务版本，并清除已被本次预览取代的其他按钮。
        st.rerun()
    if not preview or preview[0] != operation:
        return None
    req = preview[2]
    if scope != preview[1] or (req.model, req.endpoint) != live.configuration():
        discard_preview()
        st.info("输入、引用或模型已变更。旧预览已撤销，请重新预览。")
        return None
    if not any(c.request_id == req.request_id and c.status == "pending" for c in task.consents):
        st.session_state.pop(_PREVIEW, None)
        st.info("本次预览已失效，请重新预览。")
        return None
    st.session_state["visible-request"] = req.request_id
    box = st.empty()
    with box.container(border=True):
        st.subheader("发送前确认")
        st.text(f"{purpose} · {req.model}\n{req.endpoint}")
        st.caption(f"本次正文共 {len(req.prompt):,} 字符 · 输出上限 {req.max_tokens} tokens · 仅此一次")
        if req.kind == "overview":
            title = next(p.title for p in task.papers if p.paper_id == req.reading_input)
            st.text(title)
            st.warning("将发送该 PDF 全部可提取文字，包括各页内容。拒绝后仍可手写大意。")
        elif req.kind == "search":
            st.text(req.reading_input)
            st.caption("只发送搜索词和检索指令。拒绝后继续使用本地搜索。")
        else:
            if req.required_papers:
                st.caption(f"跨篇比较 · 须覆盖 {len(req.required_papers)} 篇论文")
            st.text(req.writing_intent)
            background = req.prompt.partition("\n少量相关背景（不可引用）：\n")[2]
            with st.expander(f"本次引用摘录 · {len(req.evidence_ids)} 条"):
                papers = {p.paper_id: p.title for p in task.papers}
                for item in task.evidence:
                    if item.evidence_id in req.evidence_ids:
                        where = f"PDF 第 {item.page} 页" if item.page else "摘要"
                        st.caption(f"{papers[item.paper_id]} · v{item.paper_version} · {where}")
                        st.text(item.text)
            if background:
                with st.expander("附加背景 · 仅供理解", expanded=True):
                    for row in json.loads(background):
                        st.caption(f"{papers[row['paper_id']]} · PDF 第 {row['page']} 页")
                        st.text(row["text"])
            else:
                st.caption("本次不附加背景。")
        st.caption("下方是待发送的完整消息。展开请求体可查看全部参数，不显示 API Key。")
        st.code(req.prompt, language=None, wrap_lines=True, height=220)
        with st.expander("完整请求体"):
            st.json(live.payload(req))
        yes, no = st.columns(2)
        send = yes.button("仅同意本次发送", type="primary", key="allow:" + req.request_id, width="stretch")
        deny = no.button("拒绝发送", key="deny:" + req.request_id, width="stretch")
    if not send and not deny:
        return None
    # 关闭预览后再返回给发送方，失败或超时都不能重用该按钮。
    box.empty()
    try:
        if send and not deny and not live.valid_api_key(load_settings().get(live.key_name(), "")):
            raise PermissionError("请在「模型设置」中填写有效的 API Key 后重新预览。")
        consent.decide_consent(req, allow=send and not deny)
    except PermissionError:
        discard_preview()
        raise
    st.session_state.pop(_PREVIEW, None)
    if deny:
        st.info("已拒绝，未发送内容。可以继续本地操作。")
        return None
    return req


def writing_request(task, operation, ids, intent, start, purpose, *, draft=None, include_context=False):
    if not start:
        return None
    settings = load_settings()
    model, endpoint = live.configuration(settings)
    if not live.valid_api_key(settings.get(live.key_name(settings.get("LLM_PROVIDER", "qwen")), "")):
        raise ValueError("请在「模型设置」中填写有效的 API Key。")
    req = build_request(task, "synthesis", ids, model=model, endpoint=endpoint, max_tokens=None,
                        intent=intent, include_context=include_context)
    if draft:
        if operation == "revise" and not set(draft.required_papers) <= set(req.required_papers):
            raise ValueError("请保留跨篇比较所需的全部论文，或新建段落。")
        req = replace(req, draft_id=draft.draft_id, draft_version=draft.version)
    req = replace(req, purpose=purpose)
    # An explicit click authorizes only this request, whose exact body and
    # sources are still checked and atomically consumed by the model client.
    discard_preview()
    consent.preview_request(req)
    try:
        consent.decide_consent(req, allow=True)
    except PermissionError:
        try:
            consent.revoke_consent(req.task_id, req.request_id)
        except PermissionError:
            pass
        raise
    return req


def record(request, result):
    # 仅保留用量，不写密钥、提示词和响应正文。
    path = db.DATA_DIR / "exports" / f"usage-{request.request_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    metrics = dict(request_id=request.request_id, model=request.model, kind=request.kind,
                   elapsed_ms=result.elapsed_ms, input_tokens=result.input_tokens,
                   output_tokens=result.output_tokens, estimated_cny=result.cost_cny)
    # 同目录写完再替换，避免其他会话读到半份 JSON。
    with TemporaryDirectory(dir=path.parent) as folder:
        temporary = Path(folder) / "usage.tmp"
        temporary.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
        temporary.replace(path)


def _read_metric(path, request_id):
    row = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(row, dict) or row.get("request_id") != request_id
            or row.get("kind") not in ("summary", "synthesis", "overview", "search")
            or not isinstance(row.get("model"), str)
            or type(row.get("elapsed_ms")) is not int or row["elapsed_ms"] < 0):
        raise ValueError("用量记录不完整")
    for name in ("input_tokens", "output_tokens", "estimated_cny"):
        value = row.get(name)
        valid_types = (int, float) if name == "estimated_cny" else (int,)
        if value is not None and (type(value) not in valid_types or not 0 <= value < 2**63):
            raise ValueError("用量数值无效")
    return {k: row.get(k) for k in ("request_id", "model", "kind", "elapsed_ms",
                                    "input_tokens", "output_tokens", "estimated_cny")}


def show_pending_requests(task):
    import streamlit as st

    current = st.session_state.get(_PREVIEW)
    outstanding = [c for c in task.consents if c.status in ("pending", "allowed")
                   and (not current or current[2].request_id != c.request_id)]
    if outstanding:
        with st.expander("未完成的历史请求"):
            for c in outstanding:
                if st.button(f"撤销 {c.request_id[:8]}", key=f"revoke:{c.request_id}"):
                    consent.revoke_consent(task.task_id, c.request_id)
                    st.rerun()
