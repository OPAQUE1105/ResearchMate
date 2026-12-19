"""A PDF mark has one local note; an optional evidence projection may cite it."""
from dataclasses import dataclass, replace
from uuid import uuid4

from core import database as db
from literature.evidence import create_evidence
from literature.pdf_parser import read_paper_page


@dataclass(frozen=True)
class Annotation:
    annotation_id: str
    paper_id: str
    paper_version: int
    page: int
    text: str
    note: str
    evidence_id: str | None = None


_FIELDS = "annotation_id, paper_id, paper_version, page, text, note"


def _normalized(text):
    return " ".join(text.split())


def _bounded_note(note):
    if not isinstance(note, str) or len(note) > 1200:
        raise ValueError("备注最多 1200 字。")
    return note.strip()


def _location(item):
    return item.paper_id, item.paper_version, item.page, _normalized(item.text)


def _matching(task, mark):
    return [e for e in task.evidence if e.page is not None and _location(e) == _location(mark)]


def _note_rows(conn, tid):
    return dict(conn.execute("SELECT evidence_id, note FROM evidence_notes WHERE task_id=?", (tid,)))


def _rows(conn, tid):
    return [Annotation(*row) for row in conn.execute(
        f"SELECT {_FIELDS} FROM paper_annotations WHERE task_id=? ORDER BY rowid", (tid,))]


def _project(mark, refs, notes):
    if not refs:
        return mark
    # Keep the existing evidence note if old versions left overlapping records.
    shared = next((notes[e.evidence_id] for e in reversed(refs) if e.evidence_id in notes), mark.note)
    return replace(mark, note=shared, evidence_id=refs[-1].evidence_id)


def _marks(conn, task):
    notes = _note_rows(conn, task.task_id)
    marks = {_location(mark): mark for mark in _rows(conn, task.task_id)}
    groups = {}
    for item in task.evidence:
        if item.page is not None:
            groups.setdefault(_location(item), []).append(item)
    for location, refs in groups.items():
        if location not in marks:
            paper, version, page, text = location
            marks[location] = Annotation("evidence:" + refs[-1].evidence_id, paper, version, page, text, "")
    return [_project(mark, groups.get(location, ()), notes) for location, mark in marks.items()]


def for_paper(task_id, paper_id, version):
    with db._connect(db._path) as conn:
        task = db._read(conn, task_id)
        return [m for m in _marks(conn, task) if (m.paper_id, m.paper_version) == (paper_id, version)]


def search_index(task):
    """For searching locally: notes on evidence plus reading-only marks separately."""
    with db._connect(db._path) as conn:
        marks = _marks(conn, task)
    versions = {(p.paper_id, p.version) for p in task.papers}
    by_location = {_location(m): m for m in marks if (m.paper_id, m.paper_version) in versions}
    linked = {e.evidence_id: by_location[_location(e)].note for e in task.evidence
              if e.page is not None and _location(e) in by_location}
    ordinary = [m for m in by_location.values() if m.evidence_id is None]
    return linked, ordinary


def evidence_notes(task):
    notes = db.evidence_notes(task.task_id)
    linked, _ = search_index(task)
    notes.update({(task.task_id, ref): note for ref, note in linked.items() if note})
    return notes


def _set_evidence_note(conn, tid, ref, note):
    if note:
        conn.execute("""
            INSERT INTO evidence_notes (task_id, evidence_id, note) VALUES (?, ?, ?)
            ON CONFLICT(task_id, evidence_id) DO UPDATE SET note=excluded.note
        """, (tid, ref, note))
    else:
        conn.execute("DELETE FROM evidence_notes WHERE task_id=? AND evidence_id=?", (tid, ref))


def _persist(conn, task, mark, note):
    refs = _matching(task, mark)
    if not mark.annotation_id.startswith("evidence:"):
        conn.execute("""
            INSERT INTO paper_annotations VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(annotation_id) DO UPDATE SET note=excluded.note
        """, (mark.annotation_id, task.task_id, mark.paper_id, mark.paper_version, mark.page, mark.text, note))
    for ref in refs:
        _set_evidence_note(conn, task.task_id, ref.evidence_id, note)
    return replace(mark, note=note, evidence_id=refs[-1].evidence_id if refs else None)


def _find(conn, task, annotation_id):
    item = next((m for m in _marks(conn, task) if m.annotation_id == annotation_id), None)
    if item is None:
        raise ValueError("这条标记已不存在。")
    return item


def save_mark(task_id, paper_id, version, page, text, note="", *, include=False):
    note = _bounded_note(note)
    excerpt = _normalized(text)
    if not excerpt or len(excerpt) > 4000:
        raise ValueError("请选中本页一段原文，最多 4000 字。")
    with db._connect(db._path, write=True) as conn:
        task = db._read(conn, task_id)
        paper = next((p for p in task.papers if p.paper_id == paper_id and p.version == version), None)
        if paper is None:
            raise ValueError("论文已更新，请从当前 PDF 重新选取。")
        original = read_paper_page(paper, page)
        if excerpt not in _normalized(original):
            raise ValueError("找不到选中的原文，请核对 PDF 页码。")
        location = (paper_id, version, page, excerpt)
        current = next((m for m in _marks(conn, task) if _location(m) == location), None)
        mark = current or Annotation(uuid4().hex, paper_id, version, page, excerpt, "")
        if include and not _matching(task, mark):
            evidence = create_evidence(task, paper_id, page, excerpt)
            task = db._write(conn, replace(task, evidence=[*task.evidence, evidence]), task)
        return _persist(conn, task, mark, note or mark.note)


def add(task_id, paper_id, version, page, text, note=""):
    return save_mark(task_id, paper_id, version, page, text, note)


def promote(task_id, annotation_id):
    with db._connect(db._path, write=True) as conn:
        task = db._read(conn, task_id)
        mark = _find(conn, task, annotation_id)
        if not _matching(task, mark):
            evidence = create_evidence(task, mark.paper_id, mark.page, mark.text)
            task = db._write(conn, replace(task, evidence=[*task.evidence, evidence]), task)
        return _persist(conn, task, mark, mark.note).evidence_id


def demote(task_id, annotation_id):
    with db._connect(db._path, write=True) as conn:
        task = db._read(conn, task_id)
        mark = _find(conn, task, annotation_id)
        remove = {e.evidence_id for e in _matching(task, mark)}
        if any(remove.intersection(d.evidence_ids) for d in task.drafts):
            raise ValueError("这条证据仍被草稿引用，请先在写作页移除该引用，再取消入库。")
        if mark.annotation_id.startswith("evidence:"):
            mark = replace(mark, annotation_id=uuid4().hex)
        _persist(conn, task, mark, mark.note)
        db._write(conn, replace(task, evidence=[e for e in task.evidence if e.evidence_id not in remove]), task)
        return mark.annotation_id


def update_note(task_id, annotation_id, note, *, expected):
    note = _bounded_note(note)
    with db._connect(db._path, write=True) as conn:
        task = db._read(conn, task_id)
        mark = _find(conn, task, annotation_id)
        if mark.note != expected:
            raise RuntimeError("这条备注已在其他窗口修改，请重新打开。")
        _persist(conn, task, mark, note)


def update_evidence_note(task_id, evidence_id, note, *, expected):
    note = _bounded_note(note)
    with db._connect(db._path, write=True) as conn:
        task = db._read(conn, task_id)
        item = next((e for e in task.evidence if e.evidence_id == evidence_id), None)
        if item is None:
            raise ValueError("原文证据已不存在。")
        if item.page is None:
            old = _note_rows(conn, task_id).get(evidence_id, "")
            if old != expected:
                raise RuntimeError("这条备注已在其他窗口修改，请重新打开。")
            _set_evidence_note(conn, task_id, evidence_id, note)
            return
        mark = next(m for m in _marks(conn, task) if _location(m) == _location(item))
        if mark.note != expected:
            raise RuntimeError("这条备注已在其他窗口修改，请重新打开。")
        _persist(conn, task, mark, note)


def delete(task_id, annotation_id):
    with db._connect(db._path, write=True) as conn:
        task = db._read(conn, task_id)
        mark = _find(conn, task, annotation_id)
        if _matching(task, mark):
            raise ValueError("请先取消入库，再删除标记。")
        conn.execute("DELETE FROM paper_annotations WHERE task_id=? AND annotation_id=?",
                     (task_id, annotation_id))
