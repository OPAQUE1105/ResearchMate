"""接口约定见 docs/README.md，业务逻辑待实现。"""

from core.models import Draft, Task


def create_manual_draft(task: Task, claim: str, evidence_ids: tuple[str, ...]) -> Draft:
    """创建待审核人工观点，拒绝外发时仍可使用。"""
    raise NotImplementedError("review.approval.create_manual_draft 尚未实现")


def edit_draft(task: Task, draft_id: str, claim: str, evidence_ids: tuple[str, ...]) -> Task:
    """更新观点并递增版本，清除相关批准。"""
    raise NotImplementedError("review.approval.edit_draft 尚未实现")


def review_draft(task: Task, draft_id: str, *, approve: bool) -> Task:
    """按用户决定批准或拒绝一条观点，记录对应版本。"""
    raise NotImplementedError("review.approval.review_draft 尚未实现")


def invalidate_stale(task: Task) -> Task:
    """清除失效批准并保留无关记录，来源或证据变更后调用。"""
    raise NotImplementedError("review.approval.invalidate_stale 尚未实现")


def approve_export(task: Task) -> Task:
    """核对所有纳入正文的观点，记录当前导出快照的最终批准。"""
    raise NotImplementedError("review.approval.approve_export 尚未实现")


def can_export(task: Task) -> bool:
    """复核最终批准、正文与来源是否仍匹配。"""
    raise NotImplementedError("review.approval.can_export 尚未实现")
