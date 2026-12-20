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
from literature.evidence import request_evidence
from review.approval import body, can_export, validate_download
from review import trace
from review.citation import authors, citation_plan, reference_parts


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


_BIB_TEXT_ESCAPE = str.maketrans({
    "\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "%": r"\%",
    "&": r"\&", "_": r"\_", "$": r"\$", "#": r"\#", "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
})


def _bib_entry(paper):
    # The metadata schema has no publication type. Only use a specific type
    # where the known venue or DOI supports it.
    venue = (paper.venue or "").strip()
    doi = (paper.doi or "").removeprefix("https://doi.org/").removeprefix("doi:").strip()
    anthology = re.fullmatch(r"10\.18653/v1/(\d{4}\.acl-(long|short)\.\d+)", doi, re.I)
    if anthology:
        kind, venue_field = "inproceedings", "booktitle"
        if not venue or "/" in venue:
            venue = f"Proceedings of the Annual Meeting of the Association for Computational Linguistics ({anthology.group(1)[:4]})"
    elif venue and (paper.volume or paper.issue or re.search(r"\bjournal\b", venue, re.I)):
        kind, venue_field = "article", "journal"
    elif re.search(r"\b(proceedings|conference|symposium|workshop)\b", venue, re.I):
        kind, venue_field = "inproceedings", "booktitle"
    else:
        kind, venue_field = "misc", "howpublished"
    url = (f"https://aclanthology.org/{anthology.group(1)}/" if anthology else (paper.url or "").strip())
    # Protect capitalization in titles, including technical acronyms.
    fields = [
        ("title", " ".join(paper.title.split()).translate(_BIB_TEXT_ESCAPE)),
        ("author", " and ".join(authors(paper)).translate(_BIB_TEXT_ESCAPE)),
        ("year", str(paper.year) if paper.year else ""),
        (venue_field, venue.translate(_BIB_TEXT_ESCAPE)),
        ("volume", (paper.volume or "").translate(_BIB_TEXT_ESCAPE)),
        ("number", (paper.issue or "").translate(_BIB_TEXT_ESCAPE)),
        ("pages", re.sub(r"(?<=\d)\s*[–—-]\s*(?=\d)", "--", paper.pages or "").translate(_BIB_TEXT_ESCAPE)),
        # URL and DOI are identifiers, not prose; preserve valid special characters.
        ("doi", doi.replace("{", "%7B").replace("}", "%7D")),
        ("url", url.replace("{", "%7B").replace("}", "%7D")),
    ]
    arxiv_id = None
    if kind == "misc":
        arxiv_id = re.fullmatch(r"10\.48550/arxiv\.(\d{4}\.\d{4,5}(?:v\d+)?)", doi, re.I)
        if not arxiv_id:
            arxiv_id = re.fullmatch(
                r"https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5}(?:v\d+)?)(?:\.pdf)?/?",
                (paper.url or "").strip(), re.I,
            )
    if arxiv_id:
        fields.extend([("eprint", arxiv_id.group(1)), ("archivePrefix", "arXiv")])
    lines = [f"@{kind}{{{_bib_key(paper)},"]
    for name, value in fields:
        if value:
            protected = "{" + value + "}" if name == "title" else value
            lines.append(f"  {name} = {{{protected}}},")
    return "\n".join([*lines, "}"])


def _sources(task, drafts):
    sources = {}
    for draft in drafts:
        for ref in draft.evidence_ids:
            paper, _ = request_evidence(task, ref)
            sources[paper.paper_id] = paper
    return list(sources.values())


def _bib_bytes(task, drafts):
    entries = [_bib_entry(paper) for paper, _ in citation_plan(_sources(task, drafts))]
    return ("\n\n".join(entries) + "\n").encode("utf-8") if entries else b""


def _document(task, drafts, *, single=False, rehearsal=False):
    document = Document()
    style = document.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)
    style.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "宋体")
    document.add_heading(task.name, 0)
    if task.mode == "mock":
        document.add_paragraph("离线彩排稿（模拟模式，未调用模型）" if rehearsal else "模拟模式 · 未调用外部模型")
    if single:
        checked = drafts[0].status == "approved" and drafts[0].checks
        label = "单段已确认 · 非整篇正式稿" if checked else "未审核草稿 · 仅供单段核对"
        document.add_paragraph(label, style="Subtitle")
    report = trace.build(task, drafts, rehearsal=rehearsal)
    for tag, paragraphs in report.paragraphs:
        for text in paragraphs:
            paragraph = document.add_paragraph(text)
            paragraph.paragraph_format.keep_with_next = True
        document.add_paragraph(tag, style="Caption")
    document.add_heading("参考文献", level=1)
    for paper, suffix, entry in report.references:
        if rehearsal:
            document.add_paragraph(entry)
            continue
        para = document.add_paragraph()
        para.paragraph_format.left_indent = Inches(0.5)
        para.paragraph_format.first_line_indent = Inches(-0.5)
        for text, italic in reference_parts(paper, suffix):
            para.add_run(text).italic = italic
    if report.references and not rehearsal:
        document.add_heading("BibTeX", level=1)
        for paper, _, _ in report.references:
            code = document.add_paragraph()
            code.paragraph_format.keep_together = True
            code.paragraph_format.space_after = Pt(10)
            run = code.add_run(_bib_entry(paper))
            run.font.name = "Consolas"
            run.font.size = Pt(9)
    trace.append_evidence(document, report)
    return document


def _load_saved_draft(task_id, draft_id, expected_version):
    task = db.load_task(task_id)
    draft = next((d for d in task.drafts if d.draft_id == draft_id), None)
    if draft is None or draft.version != expected_version:
        raise PermissionError("草稿已变更，请重新打开当前版本。")
    if not draft.claim.strip() or not draft.evidence_ids:
        raise ValueError("请先保存观点和关联证据。")
    validate_download(task, draft)
    return task, draft


def export_draft_bib(task_id: str, draft_id: str, expected_version: int) -> bytes:
    task, draft = _load_saved_draft(task_id, draft_id, expected_version)
    data = _bib_bytes(task, [draft])
    if db.load_task(task_id) != task:
        raise PermissionError("生成文件期间任务已改变，请重新打开当前版本。")
    return data


def export_bib(task_id: str) -> bytes:
    task = db.load_task(task_id)
    if not can_export(task):
        raise PermissionError("请先批准当前正文与导出版本。")
    data = _bib_bytes(task, body(task))
    if db.load_task(task_id) != task:
        raise PermissionError("生成文件期间任务已改变，请重新核对。")
    return data


def export_draft_docx(task_id: str, draft_id: str, expected_version: int) -> bytes:
    """Build an editable Word file for precisely one saved draft and its references."""
    task, draft = _load_saved_draft(task_id, draft_id, expected_version)
    data = BytesIO()
    _document(task, [draft], single=True).save(data)
    if db.load_task(task_id) != task:
        raise PermissionError("生成文件期间任务已改变，请重新打开当前版本。")
    return data.getvalue()


def rehearsal_docx(task_id: str) -> bytes:
    task = db.load_task(task_id)
    if task.mode != "mock" or not can_export(task):
        raise PermissionError("请先批准本次彩排导出。")
    data = BytesIO()
    _document(task, body(task), rehearsal=True).save(data)
    latest = db.load_task(task_id)
    if latest != task or not can_export(latest):
        raise RuntimeError("任务在导出时发生变化，请重新检查。")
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
