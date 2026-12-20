"""保存和回查任务中的原文摘录。"""

from typing import Literal
from uuid import uuid4

from core.models import Evidence, Paper, Task
from literature.pdf_parser import paper_texts, read_paper_page


class DuplicateEvidenceError(ValueError):
    """当前任务已保存相同来源和原文的证据。"""


def _find_paper(task: Task, paper_id: str) -> Paper:
    for paper in task.papers:
        if paper.paper_id == paper_id:
            return paper
    raise KeyError(paper_id)


def _normalize_excerpt(text: str) -> str:
    return " ".join(text.split())


def _verify_excerpt(source_text: str, excerpt: str) -> None:
    selected = _normalize_excerpt(excerpt)
    if not selected or selected not in _normalize_excerpt(source_text):
        raise ValueError("选取的原文为空或找不到，请对照来源后重新选择。")


def _evidence_key(item: Evidence) -> tuple[str, int, int | None, str, str]:
    return item.paper_id, item.paper_version, item.page, item.source, _normalize_excerpt(item.text)


def distinct_evidence(items: list[Evidence]) -> list[Evidence]:
    """同一摘录只展示最早一条，保留历史记录供已有引用回查。"""
    distinct = {}
    for item in items:
        distinct.setdefault(_evidence_key(item), item)
    return list(distinct.values())


def _new_evidence(
    task: Task, paper: Paper, page: int | None, text: str, source: Literal["pdf", "abstract"]
) -> Evidence:
    item = Evidence(uuid4().hex, paper.paper_id, paper.version, page, text.strip(), source)
    key = _evidence_key(item)
    if any(_evidence_key(existing) == key for existing in task.evidence):
        raise DuplicateEvidenceError("这条证据已保存。")
    return item


def create_evidence(task: Task, paper_id: str, page: int, text: str) -> Evidence:
    """核对页码与原文，返回带新 ID 的 PDF 证据。"""
    paper = _find_paper(task, paper_id)
    _verify_excerpt(read_paper_page(paper, page), text)
    return _new_evidence(task, paper, page, text, "pdf")


def create_abstract_evidence(task: Task, paper_id: str, abstract: str, text: str) -> Evidence:
    """核对已确认的摘要原文，标记来源为 abstract。"""
    paper = _find_paper(task, paper_id)
    _verify_excerpt(abstract, text)
    return _new_evidence(task, paper, None, text, "abstract")


def resolve_evidence(task: Task, evidence_id: str) -> tuple[Paper, Evidence]:
    """核对归属、版本及可用性，返回来源与证据。"""
    return _resolve(task, evidence_id, read_paper_page)


def request_evidence(task: Task, evidence_id: str) -> tuple[Paper, Evidence]:
    """与生成请求共用页文本。消费授权时另行重新校验整份文件。"""
    def read_page(paper, number):
        pages = paper_texts(paper)
        if type(number) is not int or not 1 <= number <= len(pages):
            raise ValueError("PDF 页码无效，页码从 1 开始。")
        return pages[number - 1]

    return _resolve(task, evidence_id, read_page)


def _resolve(task, evidence_id, read_page):
    item = next((item for item in task.evidence if item.evidence_id == evidence_id), None)
    if item is None:
        raise KeyError(evidence_id)
    paper = _find_paper(task, item.paper_id)
    if item.paper_version != paper.version:
        raise ValueError("论文版本已变更，请重新选取证据。")

    if item.source == "pdf" and item.page is not None:
        _verify_excerpt(read_page(paper, item.page), item.text)
    elif item.source != "abstract" or item.page is not None or not item.text.strip():
        raise ValueError("证据缺少有效的来源位置或原文。")
    return paper, item
