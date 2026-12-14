"""接口约定见 docs/README.md，业务逻辑待实现。"""

from core.models import Evidence, Paper, Task


def create_evidence(task: Task, paper_id: str, page: int, text: str) -> Evidence:
    """核对页码与原文，返回带新 ID 的 PDF 证据。"""
    raise NotImplementedError("literature.evidence.create_evidence 尚未实现")


def create_abstract_evidence(task: Task, paper_id: str, abstract: str, text: str) -> Evidence:
    """核对已确认的摘要原文，标记来源为 abstract。"""
    raise NotImplementedError("literature.evidence.create_abstract_evidence 尚未实现")


def resolve_evidence(task: Task, evidence_id: str) -> tuple[Paper, Evidence]:
    """核对归属、版本及可用性，返回来源与证据。"""
    raise NotImplementedError("literature.evidence.resolve_evidence 尚未实现")
