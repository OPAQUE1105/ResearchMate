"""D 模块正式外发授权接口，原子消费单次许可。"""
from dataclasses import asdict, replace
from hashlib import sha256
import json

from core import database as db
from core.models import Consent, GenerationRequest, Task
from generation.live import payload
from generation.prompts import request_prompt
from literature.evidence import request_evidence
from literature.pdf_parser import verify_paper_file


def _fingerprint(task: Task, request: GenerationRequest, *, sending: bool, body=None) -> str:
    if request.draft_id and not any(d.draft_id == request.draft_id and d.version == request.draft_version
                                    for d in task.drafts):
        raise PermissionError("当前草稿已更新，请重新预览。")
    if request.kind in ("overview", "search"):
        from literature.reading import reading_prompt
        if request.evidence_ids:
            raise PermissionError("阅读请求不应包含额外证据。")
        expected = reading_prompt(task, request.kind, request.reading_input)
    else:
        expected = request_prompt(task, request)
    if (task.mode != "live" or request.mode != task.mode or task.task_id != request.task_id
            or request.prompt != expected):
        raise PermissionError("任务或证据已经改变，请重新预览。")
    sources = [request_evidence(task, ref)[0] for ref in request.evidence_ids]
    if request.kind == "overview":
        sources = [p for p in task.papers if p.paper_id == request.reading_input]
    if sending:
        for paper in set(sources):
            if paper.pdf_path:
                verify_paper_file(paper)
    body = payload(request) if body is None else body
    data = json.dumps([asdict(request), body, [asdict(p) for p in sources]], sort_keys=True)
    return sha256(data.encode()).hexdigest()


def _change(task_id, request_id, status, request=None, *, body=None):
    def apply(task):
        if request is not None and (task.papers != snapshot.papers or task.evidence != snapshot.evidence
                                    or (request.draft_id and task.drafts != snapshot.drafts)):
            raise PermissionError("任务或证据已经改变，请重新预览。")
        old = next((c for c in task.consents if c.request_id == request_id), None)
        if status == "pending":
            if old:
                raise PermissionError("请求编号已使用。")
            task.consents.append(Consent(task_id, request_id, fingerprint, purpose=request.purpose or request.kind,
                                         model=request.model, endpoint=request.endpoint))
            return task
        expected = {"allowed": ("pending",), "denied": ("pending",),
                    "revoked": ("pending", "allowed"), "consumed": ("allowed",)}
        if not old or old.status not in expected[status]:
            raise PermissionError("许可无效或已经使用，请重新预览。")
        if request is not None and old.request_hash != fingerprint:
            raise PermissionError("请求与预览不符，请重新授权。")
        task.consents[task.consents.index(old)] = replace(
            old, status=status, outcome="unknown" if status == "consumed" else "")
        return task

    try:
        # 将 PDF 提取和指纹核对放在写锁外。锁内重查来源、许可状态和请求摘要。
        if request is not None:
            snapshot = db.load_task(task_id)
            fingerprint = _fingerprint(snapshot, request, sending=status == "consumed", body=body)
        saved = db.update_task(task_id, apply)
    except PermissionError:
        raise
    except (KeyError, ValueError, OSError) as exc:
        raise PermissionError("任务、请求或来源无效，请重新预览。") from exc
    return next(c for c in saved.consents if c.request_id == request_id)


def preview_request(request: GenerationRequest) -> Consent:
    return _change(request.task_id, request.request_id, "pending", request)


def decide_consent(request: GenerationRequest, *, allow: bool) -> Consent:
    if type(allow) is not bool:
        raise PermissionError("必须明确允许或拒绝。")
    return _change(request.task_id, request.request_id, "allowed" if allow else "denied", request)


def revoke_consent(task_id: str, request_id: str) -> Consent:
    return _change(task_id, request_id, "revoked")


def consume_consent(request: GenerationRequest) -> Consent:
    return consume_for_send(request, payload(request))


def consume_for_send(request: GenerationRequest, body: dict) -> Consent:
    """将提交给 HTTP 客户端的实际请求体与预览时的内容一起核验。"""
    return _change(request.task_id, request.request_id, "consumed", request, body=body)


def record_outcome(request: GenerationRequest, outcome: str) -> None:
    """消费后默认为结果未知，断网或进程退出都不会触发重发。"""
    def apply(task):
        item = next(c for c in task.consents if c.request_id == request.request_id)
        if item.status != "consumed" or item.outcome != "unknown" or outcome not in ("received", "failed"):
            raise RuntimeError("无法更新外发结果。")
        task.consents[task.consents.index(item)] = replace(item, outcome=outcome)
        return task
    db.update_task(request.task_id, apply)
