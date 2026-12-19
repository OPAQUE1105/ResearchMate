"""C 模块本地授权适配器。待 D 的 review.consent 可用后切换到该接口。"""
from dataclasses import asdict, replace
from hashlib import sha256
import json

from core import database as db
from core.models import Consent
from generation.live import payload
from generation.prompts import _prompt
from literature.evidence import resolve_evidence


def _fingerprint(task, request):
    if (task.mode != "live" or request.mode != task.mode or task.task_id != request.task_id
            or request.prompt != _prompt(task, request.kind, request.evidence_ids)):
        raise PermissionError("任务或证据已经改变，请重新预览。")
    sources = [asdict(resolve_evidence(task, ref)[0]) for ref in request.evidence_ids]
    data = json.dumps([asdict(request), payload(request), sources], sort_keys=True)
    return sha256(data.encode()).hexdigest()


def _change(task_id, request_id, status, request=None):
    def apply(task):
        old = next((c for c in task.consents if c.request_id == request_id), None)
        if status == "pending":
            if old:
                raise PermissionError("请求编号已使用。")
            task.consents.append(Consent(task_id, request_id, _fingerprint(task, request)))
            return task
        expected = {"allowed": ("pending",), "denied": ("pending",),
                    "revoked": ("pending", "allowed"), "consumed": ("allowed",)}
        if not old or old.status not in expected[status]:
            raise PermissionError("许可无效或已经使用，请重新预览。")
        if request is not None and old.request_hash != _fingerprint(task, request):
            raise PermissionError("请求与预览不符，请重新授权。")
        task.consents[task.consents.index(old)] = replace(old, status=status)
        return task

    saved = db.update_task(task_id, apply)
    return next(c for c in saved.consents if c.request_id == request_id)


def preview_request(request):
    return _change(request.task_id, request.request_id, "pending", request)


def decide_consent(request, *, allow):
    return _change(request.task_id, request.request_id, "allowed" if allow else "denied", request)


def revoke_consent(task_id, request_id):
    return _change(task_id, request_id, "revoked")


def consume_consent(request):
    return _change(request.task_id, request.request_id, "consumed", request)
