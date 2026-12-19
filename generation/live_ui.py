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


def discard_preview(task):
    """即使新选择无法构造请求，也要先让旧许可失效。"""
    import streamlit as st

    key = f"live:{task.task_id}"
    req = st.session_state.get(key)
    if not req:
        return
    if any(c.request_id == req.request_id and c.status in ("pending", "allowed") for c in task.consents):
        consent.revoke_consent(task.task_id, req.request_id)
        st.session_state.pop(key)
        st.rerun()
    st.session_state.pop(key)


def controls(task, operation, ids, save_generated):
    import streamlit as st

    key = f"live:{task.task_id}"
    req = st.session_state.get(key)
    try:
        model, endpoint = live.configuration()
        candidate = build_request(task, operation, ids, model=model, endpoint=endpoint)
    except ValueError:
        discard_preview(task)
        raise
    if req and replace(candidate, request_id=req.request_id) != req:
        discard_preview(task)
        req = None
    if not req:
        if st.button("预览真实请求", key=f"{key}:preview:{task.revision}"):
            consent.preview_request(candidate)
            st.session_state[key] = candidate
            st.rerun()
        return
    status = next((c.status for c in task.consents if c.request_id == req.request_id), None)
    if status not in ("pending", "allowed"):
        st.session_state.pop(key, None)
        st.rerun()
    st.write("将向阿里云百炼发送以下内容，可能产生费用。")
    st.code(req.endpoint)
    st.json(live.payload(req))
    if status == "pending":
        if st.button("拒绝发送", key=f"deny:{req.request_id}"):
            consent.decide_consent(req, allow=False)
            st.session_state.pop(key)
            st.session_state[f"writing:{task.task_id}:notice"] = "已拒绝，未发送。仍可手写观点。"
            st.rerun()
        configured = bool(load_settings().get("QWEN_API_KEY"))
        if not configured:
            st.info("请在仓库根目录 .env 填入 QWEN_API_KEY，保存后刷新页面。")
        if st.button("允许本次请求", disabled=not configured, key=f"allow:{req.request_id}"):
            consent.decide_consent(req, allow=True)
            st.rerun()
    else:
        if st.button("撤销授权", key=f"cancel:{req.request_id}"):
            consent.revoke_consent(task.task_id, req.request_id)
            st.session_state.pop(key)
            st.rerun()
        if st.button("发送一次并生成", type="primary", key=f"send:{req.request_id}"):
            st.session_state.pop(key)
            with st.spinner("等待 Qwen 返回，不会自动重发…"):
                updated = save_generated(task, req)
            st.session_state[f"writing:{task.task_id}:notice"] = (
                f"已保存 {len(updated.drafts) - len(task.drafts)} 条真实生成的待审核草稿。")
            st.rerun()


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
            or row.get("kind") not in ("summary", "synthesis")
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


def show_metrics(task):
    import streamlit as st

    current = st.session_state.get(f"live:{task.task_id}")
    for c in task.consents:
        if c.status in ("pending", "allowed") and (not current or c.request_id != current.request_id):
            if st.button(f"撤销未发送的请求 {c.request_id[:8]}", key=f"revoke:{c.request_id}"):
                consent.revoke_consent(task.task_id, c.request_id)
                st.rerun()
    rows = []
    skipped = 0
    for c in reversed(task.consents):
        if c.status != "consumed" or len(c.request_id) != 32 or not c.request_id.isalnum():
            continue
        path = db.DATA_DIR / "exports" / f"usage-{c.request_id}.json"
        try:
            rows.append(_read_metric(path, c.request_id))
        except FileNotFoundError:
            continue  # 请求超时或失败时可能没有用量记录。
        except (OSError, ValueError, RecursionError):
            skipped += 1
    if skipped:
        st.warning(f"已跳过 {skipped} 条损坏或无法读取的用量记录，草稿不受影响。")
    if rows:
        with st.expander("真实调用记录（最新在前）", expanded=True):
            st.caption("Token 与耗时来自调用记录。人民币估算未扣除免费额度或缓存优惠，以百炼账单为准。")
            st.dataframe(rows, hide_index=True, column_config={
                "estimated_cny": st.column_config.NumberColumn("估算费用（元）", format="%.7f"),
                "elapsed_ms": "耗时（毫秒）", "input_tokens": "输入 Token",
                "output_tokens": "输出 Token", "kind": "类型", "model": "模型", "request_id": "请求 ID",
            })
            st.download_button("下载用量记录", json.dumps(rows, indent=2), file_name="qwen-usage.json")
