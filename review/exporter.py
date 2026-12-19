"""生成可编辑 Word，并在正式发布前重新读取最新快照。"""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import unicodedata
from tempfile import TemporaryDirectory

from docx import Document
from docx.shared import Pt, Inches
from docx.oxml.ns import qn

from core import database as db
from literature.evidence import resolve_evidence
from review.approval import body, can_export
from review.citation import authors, citation_plan, format_citation, reference_parts


def _bib_key(paper):
    names = authors(paper)
    first = names[0] if names else "source"
    surname = first.split(",", 1)[0] if "," in first else first.split()[-1]
    def ascii_words(value):
        normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
        return re.findall(r"[A-Za-z0-9]+", normalized)
    stem = "".join(ascii_words(surname)) or "source"
    title = "".join(ascii_words(paper.title)[:2])[:24] or "paper"
    # The library has no stored BibTeX keys. Generate a stable key for this record.
    identity = "|".join((paper.doi or paper.url or paper.title, paper.paper_id))
    tail = sha256(identity.encode("utf-8")).hexdigest()[:7]
    return f"{stem}{paper.year or 'nd'}{title}-{tail}"


def _document(task, drafts):
    document = Document()
    style = document.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)
    style.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "宋体")
    document.add_heading(task.name, 0)
    if task.mode == "mock":
        document.add_paragraph("模拟模式 · 未调用外部模型")
    sources = {}
    rows = []
    for draft in drafts:
        papers = {}
        for ref in draft.evidence_ids:
            paper, _ = resolve_evidence(task, ref)
            papers[paper.paper_id] = paper
            sources[paper.paper_id] = paper
        rows.append((draft.claim, draft.english, list(papers.values())))
    plan = citation_plan(list(sources.values()))
    suffixes = {paper.paper_id: suffix for paper, suffix in plan}
    for claim, english, papers in rows:
        citations = sorted(format_citation(p, suffix=suffixes[p.paper_id])[1:-1] for p in papers)
        document.add_paragraph(claim + " (" + "; ".join(citations) + ")")
        if english:
            document.add_paragraph(english + " (" + "; ".join(citations) + ")")
    document.add_heading("参考文献", level=1)
    for paper, suffix in plan:
        para = document.add_paragraph()
        para.paragraph_format.left_indent = Inches(0.5)
        para.paragraph_format.first_line_indent = Inches(-0.5)
        for text, italic in reference_parts(paper, suffix):
            para.add_run(text).italic = italic
        key = para.add_run(f"\nBibTeX 键：{_bib_key(paper)}")
        key.font.name = "Consolas"
    return document


def export_draft_docx(task_id: str, draft_id: str, expected_version: int) -> bytes:
    """Build an editable Word file for precisely one saved draft and its references."""
    task = db.load_task(task_id)
    draft = next((d for d in task.drafts if d.draft_id == draft_id), None)
    if draft is None or draft.version != expected_version:
        raise PermissionError("草稿已变更，请重新打开当前版本。")
    if not draft.claim.strip() or not draft.evidence_ids:
        raise ValueError("请先保存观点和关联证据。")
    data = BytesIO()
    _document(task, [draft]).save(data)
    if db.load_task(task_id) != task:
        raise PermissionError("生成文件期间任务已改变，请重新打开当前版本。")
    return data.getvalue()


def export_docx(task_id: str, destination: Path) -> Path:
    task = db.load_task(task_id)
    if not can_export(task):
        raise PermissionError("请先批准当前正文与导出版本。")
    destination = Path(destination)
    if destination.suffix.lower() != ".docx":
        raise ValueError("导出文件须为 .docx。")
    document = _document(task, body(task))
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as folder:
        temporary = Path(folder) / "export.docx"
        document.save(temporary)
        # 与 A 共用 SQLite 写锁，防止审批更新与发布交错。
        with db._connect(db._path, write=True) as conn:
            latest = db._read(conn, task_id)
            if latest != task or not can_export(latest):
                raise PermissionError("生成文件期间任务已改变，请重新核对。")
            temporary.replace(destination)
    return destination
