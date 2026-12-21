"""A 的离线联调工具。只处理 mock 任务，不调用模型，也不授予外发许可。"""

from dataclasses import replace
import json
from pathlib import Path
from uuid import uuid4

import pymupdf

from core import database as db
from core.config import DEMO_FILE, ROOT
from core.models import Draft, Task
from core import claims
from review import approval
from review.exporter import rehearsal_docx
from literature.evidence import resolve_evidence
from literature.pdf_parser import import_pdf_bytes

VIDEO_SAMPLE = ROOT / "samples/papers/video-physics/video-physics-evidence.json"
_COMPARISON = (
    "三项研究采用不同的物理一致性判据。PhysQ2QBench 用自由落体的时间与位移关系检验运动。"
    "PhyWorldBench 区分画面是否符合描述与动作是否符合物理规律。"
    "VidPhysOracle 则把生成结果与物理仿真给出的参考轨迹进行比较。"
)


def _mock_only(task: Task) -> None:
    if task.mode != "mock":
        raise PermissionError("离线彩排仅适用于模拟任务。")


def _fixture(path: Path) -> Task:
    return db.decode_task(json.loads(path.read_text(encoding="utf-8")))


def _copy_sources(task: Task, sample: Task) -> Task:
    papers = {p.paper_id: replace(p, paper_id=uuid4().hex) for p in sample.papers}
    evidence = [replace(e, evidence_id=uuid4().hex, paper_id=papers[e.paper_id].paper_id)
                for e in sample.evidence]
    return replace(task, papers=list(papers.values()), evidence=evidence)


def load_video_sources(task: Task) -> Task:
    """先核对三篇原文再一次性保存，缺 PDF 时原任务不变。"""
    _mock_only(task)
    if task.papers or task.evidence or task.drafts:
        raise ValueError("请在空任务中载入演示论文。")
    updated = _copy_sources(task, _fixture(VIDEO_SAMPLE))
    for item in updated.evidence:
        resolve_evidence(updated, item.evidence_id)
    return db.save_task(updated)


def create_sample() -> Task:
    """原有课堂样例含预先保存的证据与摘要。"""
    return _single_paper_sample(practice=False)


def create_practice() -> Task:
    return _single_paper_sample(practice=True)


def practice_quote() -> str:
    return _fixture(DEMO_FILE).evidence[0].text


def _single_paper_sample(*, practice: bool) -> Task:
    """练习只带一页合成 PDF，由用户亲自保存证据、写作和核对。"""
    sample = _fixture(DEMO_FILE)
    task = Task(uuid4().hex, "新手练习 · 学生样本" if practice else sample.name)
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=480, height=396)
        ink, teal = (.09, .23, .25), (.07, .42, .38)
        page.insert_text((40, 52), "RESEARCHMATE    /    SYNTHETIC EXAMPLE", fontsize=10,
                         fontname="hebo", color=teal)
        page.insert_text((40, 110), sample.papers[0].title, fontname="tibo", fontsize=32, color=ink)
        page.insert_text((40, 138), "Chen, L.    2026", fontsize=12, color=ink)
        page.insert_text((40, 202), "Participants", fontname="hebo", fontsize=14, color=teal)
        page.insert_text((40, 240), sample.evidence[0].text, fontname="tiro", fontsize=21, color=ink)
        page.insert_text((40, 352), "For practice only", fontsize=10, color=teal)
        paper = import_pdf_bytes(task, sample.papers[0], pdf.tobytes())
    try:
        if practice:
            return db.save_practice(replace(task, papers=[paper]))
        evidence = replace(sample.evidence[0], evidence_id=uuid4().hex, paper_id=paper.paper_id)
        draft = replace(sample.drafts[0], draft_id=uuid4().hex, evidence_ids=(evidence.evidence_id,))
        return db.save_task(replace(task, papers=[paper], evidence=[evidence], drafts=[draft]))
    except Exception:
        db.source_path(paper.pdf_path).unlink(missing_ok=True)
        raise


def suggested_claim(task: Task, refs: tuple[str, ...]) -> str:
    _mock_only(task)
    items = [resolve_evidence(task, ref) for ref in refs]
    fixture = _fixture(VIDEO_SAMPLE)
    expected = {(p.sha256, e.page, e.text) for e in fixture.evidence
                for p in fixture.papers if e.paper_id == p.paper_id}
    if {(p.sha256, e.page, e.text) for p, e in items} == expected:
        return _COMPARISON
    sample = _fixture(DEMO_FILE)
    if len(items) == 1 and items[0][1].text == sample.evidence[0].text:
        return sample.drafts[0].claim
    return ""


def add_claim(task: Task, text: str, refs: tuple[str, ...]) -> Task:
    _mock_only(task)
    if not refs or not text.strip():
        raise ValueError("请选取证据并填写观点。")
    origin = "mock" if text.strip() == suggested_claim(task, refs) else "manual"
    draft = Draft(uuid4().hex, 1, text.strip(), refs, origin=origin)
    return db.save_task(replace(task, drafts=[*task.drafts, draft]))


def review_claim(task: Task, draft_id: str, text: str, *, approve: bool) -> Task:
    _mock_only(task)
    draft = next(d for d in task.drafts if d.draft_id == draft_id)
    if draft.kind != "synthesis" or not text.strip():
        raise ValueError("请填写综述正文。")
    if text.strip() != draft.claim:
        return db.save_task(approval.edit_draft(task, draft_id, text, draft.evidence_ids))
    return db.save_task(approval.review_draft(task, draft_id, approve=approve))


def body(task: Task) -> list[Draft]:
    return approval.body(task)


def approve_export(task: Task) -> Task:
    _mock_only(task)
    return db.save_task(approval.approve_export(task))


def create_complete_sample() -> Task:
    """只在新建的模拟样例中预置审批，不能作用于用户已有任务。"""
    task = Task(uuid4().hex, "三篇论文对比（模拟审批样例）")
    task = _copy_sources(task, _fixture(VIDEO_SAMPLE))
    refs = tuple(e.evidence_id for e in task.evidence)
    claim = suggested_claim(task, refs)
    if not claim:
        raise ValueError("演示证据已变化，请重新核对。")
    draft = Draft(uuid4().hex, 1, claim, refs, origin="mock")
    # 预置通过仅用于明确标为模拟审批的独立样例。
    links = (refs, *((ref,) for ref in refs))
    points = tuple(replace(c, evidence_ids=ids, support="full")
                   for c, ids in zip(claims.split_checks(draft), links, strict=True))
    draft = replace(draft, checks=points, required_papers=tuple(p.paper_id for p in task.papers))
    task.drafts.append(draft)
    return approve_export(approval.review_draft(task, draft.draft_id, approve=True))


def export_word(task_id: str) -> bytes:
    """返回可编辑的离线彩排稿，发布前重新检查版本和文件。"""
    return rehearsal_docx(task_id)
