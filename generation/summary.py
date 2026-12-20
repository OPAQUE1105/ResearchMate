import json
from uuid import uuid4

from core.models import Draft, GenerationRequest, GenerationResult, Task
from generation.prompts import citation_aliases, request_prompt


def parse_claims(task, request, result, kind, *, omitted=None):
    if (request.kind != kind or request.task_id != task.task_id or task.mode != request.mode
            or not request.request_id or result.request_id != request.request_id
            or request.prompt != request_prompt(task, request)):
        raise ValueError("请求、任务或证据已变化，请重新预览。")
    data = json.loads(result.text)
    rows = data.get("claims") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows or (kind == "summary" and len(rows) != 1):
        raise ValueError("返回的观点数量或格式不正确。")
    drafts = []
    sources = {e.evidence_id: e.paper_id for e in task.evidence}
    cited = set()
    aliases = citation_aliases(request.evidence_ids) if request.writing_intent and request.mode == "live" else {}
    allowed = set(request.evidence_ids)
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError("观点格式错误。")
        claim, ids = row.get("claim"), row.get("evidence_ids")
        if not isinstance(claim, str) or not claim.strip():
            raise ValueError("观点不能为空。")
        if ids is None or ids == []:
            if omitted is not None:
                omitted.append(index)
                continue
            raise ValueError("模型没有为其中一条观点提供引用，草稿未保存。")
        if not isinstance(ids, list):
            raise ValueError("模型返回的引用编号格式不正确，草稿未保存。")
        if any(not isinstance(ref, str) for ref in ids):
            raise ValueError("模型返回的引用编号格式不正确，草稿未保存。")
        # Only resolve this request's advertised aliases or exact selected IDs.
        ids = [aliases.get(ref.strip(), ref.strip()) if aliases else ref for ref in ids]
        if any(ref not in allowed for ref in ids):
            raise ValueError("模型引用了不在本段所选证据中的编号，草稿未保存。")
        if len(ids) != len(set(ids)):
            raise ValueError("模型为同一条观点重复引用了同一证据，草稿未保存。")
        cited.update(sources[i] for i in ids)
        english = row.get("english", "")
        if request.writing_intent and request.mode == "live" and (
                not isinstance(english, str) or not english.strip()):
            raise ValueError("模型未返回完整的中英文段落，请重新生成。")
        drafts.append(Draft(uuid4().hex, 1, claim.strip(), tuple(ids), kind=kind,
                            origin=request.mode, english=english.strip() if isinstance(english, str) else ""))
    if not drafts:
        raise ValueError("模型没有为任何观点提供引用，草稿未保存。")
    if kind == "synthesis" and len(cited) < 2 and not request.writing_intent:
        raise ValueError("综述实际引用不足两篇论文。")
    missing = set(request.required_papers) - cited
    if missing:
        titles = "、".join(p.title for p in task.papers if p.paper_id in missing)
        raise ValueError(f"跨篇比较缺少下列论文的引用，未保存草稿：{titles}")
    return drafts


def parse_summary(task: Task, request: GenerationRequest, result: GenerationResult) -> Draft:
    return parse_claims(task, request, result, "summary")[0]
