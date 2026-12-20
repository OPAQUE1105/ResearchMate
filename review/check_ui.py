"""正式写作和彩排共用的观点与原文核对面板。"""
from dataclasses import replace
from hashlib import sha256

from core import claims, database as db


def panel(st, task, draft, key):
    evidence = {e.evidence_id: e for e in task.evidence}
    papers = {p.paper_id: p for p in task.papers}
    refs = draft.evidence_ids
    locked = draft.status == "approved"

    def label(ref):
        item = evidence[ref]
        page = f"第 {item.page} 页" if item.page else "摘要"
        return f"{refs.index(ref) + 1} · {papers[item.paper_id].title} · {page}"

    checks = []
    st.markdown("**逐条核对原文**")
    st.caption("核对中英文含义、数值、否定词、比较基线和实验条件。长句中有多个结论时，可先换行拆分并保存。")
    for n, point in enumerate(claims.checks_for(draft), 1):
        prefix = f"check:{key}:{draft.status}:{n}"
        with st.container(border=True):
            st.caption(f"观点 {n}")
            if point.text:
                st.text(point.text)
            if point.english:
                st.text(point.english)
            flags = claims.reminders(point)
            if flags:
                st.caption("重点核对　" + " · ".join(flags))
            chosen = st.multiselect("支撑这条观点的摘录", refs, default=point.evidence_ids,
                                    format_func=label, key=prefix + ":refs", disabled=locked)
            for ref in chosen:
                item = evidence[ref]
                st.caption(label(ref) + f" · 来源 v{item.paper_version}")
                st.text(item.text)
            refs_key = sha256(repr(chosen).encode()).hexdigest()[:12]
            default = point.support if tuple(chosen) == point.evidence_ids else "pending"
            status = st.radio("原文支持程度", list(claims.SUPPORT), format_func=claims.SUPPORT.get,
                              index=list(claims.SUPPORT).index(default), horizontal=True,
                              key=f"{prefix}:support:{refs_key}", disabled=locked or not chosen)
            if status in ("partial", "none"):
                st.warning("请修订正文、补充原文或不采用本段。")
            checks.append(replace(point, evidence_ids=tuple(chosen), support=status if chosen else "pending"))

    if locked:
        if st.button("重新核对", key=key + ":reopen"):
            db.save_task(claims.assign_checks(task, draft.draft_id,
                          [replace(c, support="pending") for c in checks]))
            st.rerun()
        return task, False
    updated = claims.assign_checks(task, draft.draft_id, checks)
    if st.button("保存核对进度", key=key + ":progress", disabled=tuple(checks) == draft.checks):
        db.save_task(updated)
        st.rerun()
    try:
        claims.validate_checks(replace(draft, checks=tuple(checks)), complete=True)
        claims.coverage(task, draft)
    except ValueError as error:
        st.caption(str(error))
        return updated, False
    return updated, True
