import json
from uuid import uuid4

from core.models import Draft, GenerationRequest, GenerationResult, Task
from generation.prompts import _prompt


def parse_claims(task, request, result, kind):
    if (request.kind != kind or request.task_id != task.task_id or task.mode != request.mode
            or not request.request_id or result.request_id != request.request_id
            or request.prompt != _prompt(task, kind, request.evidence_ids)):
        raise ValueError("请求、任务或证据已变化，请重新预览。")
    data = json.loads(result.text)
    rows = data.get("claims") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows or (kind == "summary" and len(rows) != 1):
        raise ValueError("返回的观点数量或格式不正确。")
    drafts = []
    sources = {e.evidence_id: e.paper_id for e in task.evidence}
    cited = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("观点格式错误。")
        claim, ids = row.get("claim"), row.get("evidence_ids")
        if not isinstance(claim, str) or not claim.strip():
            raise ValueError("观点不能为空。")
        if (not isinstance(ids, list) or not ids
                or any(not isinstance(i, str) or i not in request.evidence_ids for i in ids)
                or len(ids) != len(set(ids))):
            raise ValueError("存在未知、未选择、重复或缺失的引用。")
        cited.update(sources[i] for i in ids)
        drafts.append(Draft(uuid4().hex, 1, claim.strip(), tuple(ids), kind=kind, origin=request.mode))
    if kind == "synthesis" and len(cited) < 2:
        raise ValueError("综述实际引用不足两篇论文。")
    return drafts


def parse_summary(task: Task, request: GenerationRequest, result: GenerationResult) -> Draft:
    return parse_claims(task, request, result, "summary")[0]
