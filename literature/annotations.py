"""Local PDF underlines, separate from the evidence used for writing."""
from dataclasses import dataclass, replace
from uuid import uuid4

from core import database as db
from literature.evidence import create_evidence, resolve_evidence
from literature.pdf_parser import read_paper_page


@dataclass(frozen=True)
class Annotation:
    annotation_id: str
    paper_id: str
    paper_version: int
    page: int
    text: str
    note: str


_FIELDS = "annotation_id, paper_id, paper_version, page, text, note"


def _normalized(text):
    return " ".join(text.split())


def _bounded_note(note):
    if not isinstance(note, str) or len(note) > 1200:
        raise ValueError("备注最多 1200 字。")
    return note.strip()


def for_paper(task_id: str, paper_id: str, version: int) -> list[Annotation]:
    with db._connect(db._path) as conn:
        rows = conn.execute(
            f"SELECT {_FIELDS} FROM paper_annotations WHERE task_id=? AND paper_id=? AND paper_version=? ORDER BY rowid",
            (task_id, paper_id, version),
        ).fetchall()
    return [Annotation(*row) for row in rows]



def search_index(task):
    """Local note text for existing evidence plus separately searchable underlines."""
    with db._connect(db._path) as conn:
        rows = conn.execute(
            f"SELECT {_FIELDS} FROM paper_annotations WHERE task_id=? ORDER BY rowid DESC",
            (task.task_id,),
        ).fetchall()
    versions = {(p.paper_id, p.version) for p in task.papers}
    def location(item):
        return item.paper_id, item.paper_version, item.page, _normalized(item.text)
    evidence = {}
    for item in task.evidence:
        if item.page is not None:
            evidence.setdefault(location(item), []).append(item.evidence_id)
    linked, standalone = {}, []
    for row in rows:
        mark = Annotation(*row)
        if (mark.paper_id, mark.paper_version) not in versions:
            continue
        refs = evidence.get(location(mark), ())
        if refs:
            for ref in refs:
                linked[ref] = mark.note
        else:
            standalone.append(mark)
    return linked, standalone


def _find(conn, task_id, annotation_id):
    row = conn.execute(f"SELECT {_FIELDS} FROM paper_annotations WHERE task_id=? AND annotation_id=?",
                       (task_id, annotation_id)).fetchone()
    if not row:
        raise ValueError("这条批注已不存在。")
    return Annotation(*row)


def add(task_id: str, paper_id: str, version: int, page: int, text: str, note: str = "") -> Annotation:
    note = _bounded_note(note)
    excerpt = _normalized(text)
    if not excerpt or len(excerpt) > 4000:
        raise ValueError("请选中本页一段原文，最多 4000 字。")
    with db._connect(db._path, write=True) as conn:
        task = db._read(conn, task_id)
        paper = next((p for p in task.papers if p.paper_id == paper_id and p.version == version), None)
        if paper is None:
            raise ValueError("论文已更新，请从当前 PDF 重新选取。")
        if excerpt not in _normalized(read_paper_page(paper, page)):
            raise ValueError("找不到选中的原文，请核对 PDF 页码。")
        if conn.execute(
            "SELECT 1 FROM paper_annotations WHERE task_id=? AND paper_id=? AND paper_version=? AND page=? AND text=?",
            (task_id, paper_id, version, page, excerpt),
        ).fetchone():
            raise ValueError("这段原文已经画过线，可编辑已有批注。")
        item = Annotation(uuid4().hex, paper_id, version, page, excerpt, note)
        conn.execute("INSERT INTO paper_annotations VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (item.annotation_id, task_id, paper_id, version, page, excerpt, note))
    return item


def update_note(task_id: str, annotation_id: str, note: str, *, expected: str) -> None:
    note = _bounded_note(note)
    with db._connect(db._path, write=True) as conn:
        item = _find(conn, task_id, annotation_id)
        if item.note != expected:
            raise RuntimeError("这条批注已在其他窗口修改。请重新打开。")
        conn.execute("UPDATE paper_annotations SET note=? WHERE task_id=? AND annotation_id=?",
                     (note, task_id, annotation_id))


def delete(task_id: str, annotation_id: str) -> None:
    with db._connect(db._path, write=True) as conn:
        if not conn.execute("DELETE FROM paper_annotations WHERE task_id=? AND annotation_id=?",
                            (task_id, annotation_id)).rowcount:
            raise ValueError("这条批注已不存在。")


def matching_evidence(task, annotation):
    return next((e for e in task.evidence if (e.paper_id, e.paper_version, e.page, _normalized(e.text)) ==
                 (annotation.paper_id, annotation.paper_version, annotation.page, annotation.text)), None)


def promote(task_id: str, annotation_id: str) -> str:
    """Explicitly copy a local annotation into writing evidence without consuming the annotation."""
    with db._connect(db._path, write=True) as conn:
        item = _find(conn, task_id, annotation_id)
        task = db._read(conn, task_id)
        paper = next((p for p in task.papers if p.paper_id == item.paper_id and p.version == item.paper_version), None)
        if paper is None:
            raise ValueError("来源已换版，不能将旧批注加入当前证据。")
        evidence = matching_evidence(task, item)
        if evidence is None:
            evidence = create_evidence(task, item.paper_id, item.page, item.text)
            saved = db._write(conn, replace(task, evidence=[*task.evidence, evidence]), task)
            resolve_evidence(saved, evidence.evidence_id)
        if item.note:
            conn.execute("INSERT OR IGNORE INTO evidence_notes VALUES (?, ?, ?)",
                         (task_id, evidence.evidence_id, item.note))
        return evidence.evidence_id
