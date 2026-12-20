"""同一事务内核对快照关系和新旧版本。业务审批指纹由审核方负责。"""

from dataclasses import replace

from core.models import Task

_TRANSITIONS = {
    "pending": {"allowed", "denied", "revoked"},
    "allowed": {"revoked", "consumed"},
    "denied": set(),
    "revoked": set(),
    "consumed": set(),
}


def _required(text: str) -> None:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("标识、名称或内容不能为空。")


def _positive(version: int) -> None:
    if type(version) is not int or version < 1:
        raise ValueError("版本和 PDF 页码必须是正整数。")


def record_ids(task: Task) -> set[tuple[str, str]]:
    ids = set()
    for kind, collection, key in (
        ("task", [task], "task_id"),
        ("paper", task.papers, "paper_id"),
        ("evidence", task.evidence, "evidence_id"),
        ("overview", task.overviews, "note_id"),
        ("draft", task.drafts, "draft_id"),
        ("request", task.consents, "request_id"),
    ):
        for item in collection:
            identifier = getattr(item, key)
            _required(identifier)
            if (kind, identifier) in ids:
                raise ValueError("同一类型的记录 ID 不能重复。")
            ids.add((kind, identifier))
    return ids


def _check_consents(task: Task, previous: Task) -> None:
    old = {c.request_id: c for c in previous.consents}
    for consent in task.consents:
        _required(consent.request_hash)
        if consent.task_id != task.task_id or consent.status not in _TRANSITIONS:
            raise ValueError("授权不属于当前任务或状态无效。")
        before = old.pop(consent.request_id, None)
        if before is None:
            if consent.status != "pending":
                raise ValueError("新请求必须先保存待授权预览。")
        elif (replace(before, status=consent.status, outcome=consent.outcome) != consent or
              consent.status != before.status and consent.status not in _TRANSITIONS[before.status]):
            raise RuntimeError("请求内容或授权状态发生冲突，请重新预览。")
        if consent.outcome and (consent.status != "consumed" or consent.outcome not in ("unknown", "received", "failed")):
            raise ValueError("外发结果状态无效。")
        if before and before.outcome and before.outcome != consent.outcome and not (
            before.outcome == "unknown" and consent.outcome in ("received", "failed")
        ):
            raise RuntimeError("已记录的调用结果不能回退。")
    if old:
        raise RuntimeError("不能移除已保存的授权历史。")


def validate_snapshot(task: Task, previous: Task) -> Task:
    _required(task.name)
    if task.name != task.name.strip():
        raise ValueError("请去掉任务名称开头和结尾的空格。")
    if task.mode not in ("mock", "live") or task.mode != previous.mode:
        raise ValueError("任务模式无效或已改变。")
    _check_consents(task, previous)
    old_papers = {p.paper_id: p for p in previous.papers}
    papers = {p.paper_id: p for p in task.papers}
    for paper in task.papers:
        _positive(paper.version)
        if bool(paper.pdf_path) != bool(paper.sha256):
            raise ValueError("PDF 路径与指纹必须同时提供。")
        old = old_papers.get(paper.paper_id)
        if old and paper != old and paper.version <= old.version:
            raise RuntimeError("更换论文或书目必须递增来源版本。")

    old_notes = {n.note_id: n for n in previous.overviews}
    seen = set()
    for note in task.overviews:
        _required(note.text)
        _positive(note.paper_version)
        paper = papers.get(note.paper_id)
        key = (note.paper_id, note.paper_version)
        if not paper or key in seen or (paper.version != note.paper_version and old_notes.get(note.note_id) != note):
            raise ValueError("每个论文版本只能保存一份大意，请核对来源版本。")
        seen.add(key)

    old_evidence = {e.evidence_id: e for e in previous.evidence}
    evidence = {e.evidence_id: e for e in task.evidence}
    stale = set()
    for item in task.evidence:
        _required(item.text)
        _positive(item.paper_version)
        if item.source == "pdf":
            _positive(item.page)
        elif item.source != "abstract" or item.page is not None:
            raise ValueError("证据来源或页码无效。")
        paper = papers.get(item.paper_id)
        if not paper:
            raise ValueError("证据必须引用本任务的论文。")
        old = old_evidence.get(item.evidence_id)
        if old and old != item:
            raise ValueError("修改原文必须使用新的证据 ID。")
        if item.paper_version != paper.version:
            if not old:
                raise ValueError("新证据必须来自当前版本。")
            stale.add(item.evidence_id)

    old_drafts = {d.draft_id: d for d in previous.drafts}
    drafts = {}
    invalidated = set()
    for draft in task.drafts:
        _required(draft.claim)
        if not isinstance(draft.english, str):
            raise ValueError("英文段落格式无效。")
        _positive(draft.version)
        if (draft.kind not in ("summary", "synthesis") or draft.origin not in ("manual", task.mode)
                or draft.status not in ("pending", "approved", "rejected")):
            raise ValueError("草稿类型、来源或状态无效。")
        refs = draft.evidence_ids
        if not isinstance(refs, tuple) or not refs or not set(refs) <= evidence.keys():
            raise ValueError("草稿必须关联本任务的证据。")
        old = old_drafts.get(draft.draft_id)
        if old and old != replace(draft, status=old.status, checks=old.checks) and draft.version <= old.version:
            raise RuntimeError("修改草稿必须递增版本。")
        if draft.checks:
            from core.claims import validate_checks
            validate_checks(draft, complete=False)
        if old and old.checks != draft.checks and old.status == "approved" and draft.status == "approved":
            raise ValueError("变更核对记录前请先撤回本段确认。")
        if stale.intersection(refs):
            if not old or old.evidence_ids != refs or draft.status == "approved" and old.status != "approved":
                raise ValueError("请先重新选取当前版本的证据。")
            invalidated.add(draft.draft_id)
        if old and old.version != draft.version:
            invalidated.add(draft.draft_id)
        if draft.draft_id in invalidated and draft.status == "approved":
            draft = replace(draft, status="pending", checks=())
        drafts[draft.draft_id] = draft

    body = [d for d in drafts.values() if d.kind == "synthesis" and d.status != "rejected"]
    old_body = [d for d in previous.drafts if d.kind == "synthesis" and d.status != "rejected"]
    approvals = {}
    for approval in task.approvals:
        _required(approval.snapshot_hash)
        key = approval.draft_id
        if approval.task_id != task.task_id or key in approvals:
            raise ValueError("审批不属于当前任务或记录重复。")
        if key is None:
            if (body != old_body or task.name != previous.name) and approval in previous.approvals:
                continue
            if approval.draft_version is not None or not body or any(d.status != "approved" for d in body):
                raise ValueError("最终批准需要已逐条批准的正文。")
        else:
            draft = drafts.get(key)
            if approval in previous.approvals and (key in invalidated or not draft or draft.status != "approved"):
                continue
            if not draft or draft.version != approval.draft_version or draft.status != "approved":
                raise ValueError("审批必须匹配本任务的已批准草稿及版本。")
        approvals[key] = approval
    if any(d.status == "approved" and d.draft_id not in approvals for d in drafts.values()):
        raise ValueError("已批准的观点缺少对应审批记录。")
    return replace(task, drafts=list(drafts.values()), approvals=list(approvals.values()))
