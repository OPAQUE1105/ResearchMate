"""独立观点审核与最终导出快照。调用方负责保存任务。"""
from dataclasses import asdict, replace
from hashlib import sha256
import json
from uuid import uuid4

from core.models import Approval, Draft, Task
from core.claims import coverage, validate_checks
from literature.evidence import request_evidence
from literature.pdf_parser import verify_paper_file


def _validate(task, claim, evidence_ids, verified_files=None):
    if not claim.strip() or not evidence_ids or len(set(evidence_ids)) != len(evidence_ids):
        raise ValueError("请输入观点并选择不重复的证据。")
    # 同一次审核或发布中，每个 PDF 只重新核对一次文件指纹。
    verified_files = set() if verified_files is None else verified_files
    sources = [request_evidence(task, ref) for ref in evidence_ids]
    for paper, item in sources:
        if item.source == "pdf" and paper not in verified_files:
            verify_paper_file(paper)
            verified_files.add(paper)
    return sources


def create_manual_draft(task: Task, claim: str, evidence_ids: tuple[str, ...]) -> Draft:
    _validate(task, claim, evidence_ids)
    return Draft(uuid4().hex, 1, claim.strip(), evidence_ids)


def _find(task, draft_id):
    for draft in task.drafts:
        if draft.draft_id == draft_id:
            return draft
    raise KeyError(draft_id)


def _replace_draft(task, draft):
    return replace(task, drafts=[draft if d.draft_id == draft.draft_id else d for d in task.drafts],
                   approvals=[a for a in task.approvals if a.draft_id not in (None, draft.draft_id)])


def edit_draft(task: Task, draft_id: str, claim: str, evidence_ids: tuple[str, ...]) -> Task:
    _validate(task, claim, evidence_ids)
    draft = _find(task, draft_id)
    if (claim.strip(), evidence_ids) == (draft.claim, draft.evidence_ids):
        return task
    return _replace_draft(task, replace(draft, claim=claim.strip(), evidence_ids=evidence_ids,
                                       version=draft.version + 1, status="pending", origin="manual", checks=()))


def _stamp(task, draft, verified_files=None):
    validate_checks(draft, complete=True)
    coverage(task, draft)
    verified = _validate(task, draft.claim, draft.evidence_ids, verified_files)
    sources = [(asdict(p), asdict(e)) for p, e in verified]
    fields = asdict(draft)
    if not draft.english:
        fields.pop("english")
    content = json.dumps([task.task_id, fields, sources], sort_keys=True)
    return Approval(task.task_id, sha256(content.encode()).hexdigest(), draft.draft_id, draft.version)


def validate_download(task: Task, draft: Draft) -> None:
    """单段允许下载待审稿，已确认的标记必须有当前版本的核对记录。"""
    if draft.status == "approved" and draft.checks:
        if _stamp(task, draft) not in task.approvals:
            raise PermissionError("段落确认已失效，请重新核对。")
    else:
        _validate(task, draft.claim, draft.evidence_ids)


def review_draft(task: Task, draft_id: str, *, approve: bool) -> Task:
    draft = replace(_find(task, draft_id), status="approved" if approve else "rejected")
    updated = _replace_draft(task, draft)
    if approve:
        updated.approvals.append(_stamp(updated, draft))
    return updated


def body(task):
    return [d for d in task.drafts if d.kind == "synthesis" and d.status != "rejected"]


def _final(task, verified_files=None):
    included = body(task)
    if not included or any(d.status != "approved" for d in included):
        raise PermissionError("请先逐条批准正文。")
    verified_files = set() if verified_files is None else verified_files
    stamps = [_stamp(task, d, verified_files) for d in included]
    if any(a not in task.approvals for a in stamps):
        raise PermissionError("正文或来源已经改变，请重新审核。")
    content = json.dumps([task.name, [a.snapshot_hash for a in stamps]])
    return Approval(task.task_id, sha256(content.encode()).hexdigest())


def can_export(task: Task) -> bool:
    try:
        return _final(task) in task.approvals
    except (PermissionError, ValueError, KeyError, OSError):
        return False


def invalidate_stale(task: Task) -> Task:
    drafts = []
    approvals = []
    verified_files = set()
    for draft in task.drafts:
        if draft.status == "approved":
            try:
                stamp = _stamp(task, draft, verified_files)
                if stamp not in task.approvals:
                    raise ValueError("审批已失效")
                approvals.append(stamp)
            except (ValueError, KeyError, OSError):
                draft = replace(draft, status="pending", checks=())
        drafts.append(draft)
    updated = replace(task, drafts=drafts, approvals=approvals)
    try:
        final = _final(updated, verified_files)
        if final in task.approvals:
            updated.approvals.append(final)
    except (PermissionError, ValueError, KeyError, OSError):
        pass
    return updated


def approve_export(task: Task) -> Task:
    try:
        final = _final(task)
    except (ValueError, KeyError, OSError) as exc:
        raise PermissionError("正文或来源无效，请重新审核。") from exc
    return replace(task, approvals=[a for a in task.approvals if a.draft_id is not None] + [final])
