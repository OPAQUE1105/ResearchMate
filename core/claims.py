"""逐句核对。规则仅提示需要关注的表述，不替代人工判断。"""
from dataclasses import replace
import re

from core.models import ClaimCheck, Draft

SUPPORT = {"pending": "未核对", "full": "完全支持", "partial": "部分支持", "none": "无支持"}


def sentences(text):
    # 保留小数点和缩写内部的点，用户可用换行主动分隔复合观点。
    return [s.strip() for s in re.split(r"(?<=[。！？；!?;])\s*|(?<=\.)\s+(?=[A-Z\u3400-\u9fff])|\n+", text)
            if s.strip()]


def split_checks(draft: Draft) -> tuple[ClaimCheck, ...]:
    primary, english = sentences(draft.claim), sentences(draft.english)
    if len(primary) == len(english):
        pairs = zip(primary, english)
    else:
        # 句数不同，不能假定两种语言逐句对应。
        pairs = [(s, "") for s in primary] + [("", s) for s in english]
    return tuple(ClaimCheck(a, b, draft.evidence_ids) for a, b in pairs)


def checks_for(draft):
    return draft.checks or split_checks(draft)


def validate_checks(draft, *, complete):
    if not draft.checks:
        raise ValueError("请逐条核对观点与原文。")
    for attr, text in (("text", draft.claim), ("english", draft.english)):
        actual = [getattr(c, attr) for c in draft.checks if getattr(c, attr)]
        if actual != sentences(text):
            raise ValueError("正文与核对记录不一致，请重新核对。")
    if any(not (c.text or c.english) or c.support not in SUPPORT
           or len(set(c.evidence_ids)) != len(c.evidence_ids)
           or not set(c.evidence_ids) <= set(draft.evidence_ids) for c in draft.checks):
        raise ValueError("核对记录含无效观点或引用。")
    if complete:
        if any(c.support != "full" or not c.evidence_ids for c in draft.checks):
            raise ValueError("每条观点都须关联原文并由你判定为完全支持。")
        if {r for c in draft.checks for r in c.evidence_ids} != set(draft.evidence_ids):
            raise ValueError("仍有引用未关联到具体观点。请补充关联或移除未使用的引用。")


def coverage(task, draft):
    if draft.required_papers:
        cited = {e.paper_id for e in task.evidence if e.evidence_id in draft.evidence_ids}
        if len(cited) < 2 or not set(draft.required_papers) <= cited:
            raise ValueError("跨篇比较需要覆盖本次指定的全部论文，请补全引用。")


def assign_checks(task, draft_id, checks):
    """保存独立核对结果。改动即撤回本段与整篇批准。"""
    draft = next(d for d in task.drafts if d.draft_id == draft_id)
    updated = replace(draft, checks=tuple(checks), status="pending")
    validate_checks(updated, complete=False)
    return replace(task, drafts=[updated if d == draft else d for d in task.drafts],
                   approvals=[a for a in task.approvals if a.draft_id not in (None, draft_id)])


def reminders(point):
    wording = point.text + " " + point.english
    rules = [
        ("数值和单位", r"\d|[一二三四五六七八九十百两]+[倍成]|倍增|翻倍|double|triple|quadrupl"),
        ("否定和方向", r"没有|并非|不|无|未|否|下降|减少|\b(no|not|never|neither|less|decreased)\b"),
        ("比较对象和基线", r"相比|优于|低于|超过|提高|更|均|都|比|差异|显著|than|versus|improv|higher|lower"),
        ("实验条件和适用范围", r"仅|只|如果|条件|当|样本|所有|全部|必然|始终|从静止|\b(if|under|all|only|always|when)\b"),
    ]
    return [name for name, pattern in rules if re.search(pattern, wording, re.I)]
