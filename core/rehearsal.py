"""A 的离线联调工具。只处理 mock 任务，不调用模型，也不授予外发许可。"""

from dataclasses import asdict, replace
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from uuid import uuid4

from docx import Document
import pymupdf

from core import database as db
from core.config import DEMO_FILE, ROOT
from core.models import Approval, Draft, Task
from core.task_manager import open_task
from literature.evidence import resolve_evidence
from literature.pdf_parser import import_pdf_bytes

VIDEO_SAMPLE = ROOT / "samples/papers/video-physics/video-physics-evidence.json"
_COMPARISON = (
    "三项研究采用不同的物理一致性判据。PhysQ2QBench 用自由落体的时间与位移关系检验运动，"
    "PhyWorldBench 区分画面是否符合描述与动作是否符合物理规律，"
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
    """复制公共样例并补一页明确标注的合成 PDF，方便离线回查。"""
    sample = _fixture(DEMO_FILE)
    task = Task(uuid4().hex, sample.name)
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((60, 80), "ResearchMate / Synthetic example", fontsize=18)
        page.insert_text((60, 130), sample.evidence[0].text)
        paper = import_pdf_bytes(task, sample.papers[0], pdf.tobytes())
    evidence = replace(sample.evidence[0], evidence_id=uuid4().hex, paper_id=paper.paper_id)
    draft = replace(sample.drafts[0], draft_id=uuid4().hex, evidence_ids=(evidence.evidence_id,))
    try:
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


def _stamp(task: Task, draft: Draft) -> Approval:
    sources = [(asdict(p), asdict(e)) for p, e in
               (resolve_evidence(task, ref) for ref in draft.evidence_ids)]
    content = json.dumps([task.task_id, asdict(draft), sources], sort_keys=True)
    return Approval(task.task_id, sha256(content.encode()).hexdigest(), draft.draft_id, draft.version)


def review_claim(task: Task, draft_id: str, text: str, *, approve: bool) -> Task:
    _mock_only(task)
    draft = next((d for d in task.drafts if d.draft_id == draft_id), None)
    if draft is None:
        raise KeyError(draft_id)
    if draft.kind != "synthesis" or not text.strip():
        raise ValueError("请填写综述正文。")
    approvals = [a for a in task.approvals if a.draft_id not in (None, draft_id)]
    if text.strip() != draft.claim:
        updated = replace(draft, claim=text.strip(), version=draft.version + 1, status="pending", origin="manual")
    else:
        updated = replace(draft, status="approved" if approve else "rejected")
        if approve:
            approvals.append(_stamp(task, updated))
    drafts = [updated if d.draft_id == draft_id else d for d in task.drafts]
    return db.save_task(replace(task, drafts=drafts, approvals=approvals))


def body(task: Task) -> list[Draft]:
    return [d for d in task.drafts if d.kind == "synthesis" and d.status != "rejected"]


def _final(task: Task) -> Approval:
    _mock_only(task)
    included = body(task)
    if not included or any(d.status != "approved" for d in included):
        raise PermissionError("请先逐条审核正文。")
    stamps = [_stamp(task, draft) for draft in included]
    if any(stamp not in task.approvals for stamp in stamps):
        raise PermissionError("正文或原文已改变，请重新审核。")
    content = json.dumps([task.name, [a.snapshot_hash for a in stamps]])
    return Approval(task.task_id, sha256(content.encode()).hexdigest())


def approve_export(task: Task) -> Task:
    approvals = [a for a in task.approvals if a.draft_id is not None]
    return db.save_task(replace(task, approvals=[*approvals, _final(task)]))


def create_complete_sample() -> Task:
    """只在新建的模拟样例中预置审批，不能作用于用户已有任务。"""
    task = Task(uuid4().hex, "三篇论文对比（模拟审批样例）")
    task = _copy_sources(task, _fixture(VIDEO_SAMPLE))
    refs = tuple(e.evidence_id for e in task.evidence)
    claim = suggested_claim(task, refs)
    if not claim:
        raise ValueError("演示证据已变化，请重新核对。")
    draft = Draft(uuid4().hex, 1, claim, refs, status="approved", origin="mock")
    task.drafts.append(draft)
    task.approvals.append(_stamp(task, draft))
    task.approvals.append(_final(task))
    return db.save_task(task)


def export_word(task_id: str) -> bytes:
    """返回可编辑的离线彩排稿，发布前重新检查版本和文件。"""
    task = open_task(task_id)
    if _final(task) not in task.approvals:
        raise PermissionError("请先批准本次导出。")
    document = Document()
    document.add_heading(task.name, 0)
    document.add_paragraph("离线彩排稿（模拟模式，未调用模型）")
    papers = {}
    for draft in body(task):
        citations = []
        for ref in draft.evidence_ids:
            paper, item = resolve_evidence(task, ref)
            index = papers.setdefault(paper, len(papers) + 1)
            where = f"第 {item.page} 页" if item.page else "摘要"
            citations.append(f"[{index}，{where}]")
        document.add_paragraph(draft.claim + " " + " ".join(citations))
    document.add_heading("参考文献", 1)
    for paper, index in papers.items():
        entry = " ".join(str(v) for v in (paper.author, paper.year, paper.title, paper.url or paper.doi) if v)
        document.add_paragraph(f"[{index}] {entry}")
    buffer = BytesIO()
    document.save(buffer)
    if open_task(task_id) != task:
        raise RuntimeError("任务在导出时发生变化，请重新检查。")
    return buffer.getvalue()
