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


def submit_writing(task, ids, intent, save_generated, *, draft=None, include_context=True):
    """The visible Generate/Send action authorizes exactly one disclosed request."""
    model, endpoint = live.configuration()
    request = build_request(task, "synthesis", ids, model=model, endpoint=endpoint, intent=intent,
                            include_context=include_context)
    consent.preview_request(request)
    consent.decide_consent(request, allow=True)
    return save_generated(task, request, revision_of=draft)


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


def show_metrics(task):
    import streamlit as st

    outstanding = [c for c in task.consents if c.status in ("pending", "allowed")]
    if outstanding:
        with st.expander("未完成的历史请求"):
            for c in outstanding:
                if st.button(f"撤销 {c.request_id[:8]}", key=f"revoke:{c.request_id}"):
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
        with st.expander("真实调用记录（最新在前）", expanded=False):
            st.caption("Token 与耗时来自调用记录。人民币估算未扣除免费额度或缓存优惠，以服务账单为准；同济调用不估算人民币费用。")
            st.dataframe(rows, hide_index=True, column_config={
                "estimated_cny": st.column_config.NumberColumn("估算费用（元）", format="%.7f"),
                "elapsed_ms": "耗时（毫秒）", "input_tokens": "输入 Token",
                "output_tokens": "输出 Token", "kind": "类型", "model": "模型", "request_id": "请求 ID",
            })
            st.download_button("下载用量记录", json.dumps(rows, indent=2), file_name="qwen-usage.json")
