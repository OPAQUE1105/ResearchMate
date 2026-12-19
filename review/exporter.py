"""生成可编辑 Word，并在正式发布前重新读取最新快照。"""
from pathlib import Path
from tempfile import TemporaryDirectory

from docx import Document
from docx.shared import Pt, Inches
from docx.oxml.ns import qn

from core import database as db
from literature.evidence import resolve_evidence
from review.approval import body, can_export
from review.citation import citation_plan, format_citation, reference_parts


def export_docx(task_id: str, destination: Path) -> Path:
    task = db.load_task(task_id)
    if not can_export(task):
        raise PermissionError("请先批准当前正文与导出版本。")
    destination = Path(destination)
    if destination.suffix.lower() != ".docx":
        raise ValueError("导出文件须为 .docx。")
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
    for draft in body(task):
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
