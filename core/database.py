"""本地 SQLite 任务快照。每次操作独立连接，写事务先锁定再读版本。"""

from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path
import sqlite3

from core.config import DATA_DIR, ROOT
from core.models import Approval, ClaimCheck, Consent, Draft, Evidence, Overview, Paper, Task
from core.validation import record_ids, validate_snapshot

_path = DATA_DIR / "researchmate.sqlite3"


@contextmanager
def _connect(path: Path, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    try:
        with closing(sqlite3.connect(path, timeout=5)) as conn, conn:
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
    except sqlite3.Error as exc:
        raise RuntimeError("无法读写本地数据库，请检查权限或稍后重试。") from exc


def init_db(path: Path = DATA_DIR / "researchmate.sqlite3") -> None:
    """选择本次运行的数据库，重复初始化不覆盖任何记录。"""
    global _path
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _connect(path) as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS tasks (
                task_id TEXT PRIMARY KEY, name TEXT NOT NULL, snapshot TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS onboarding (
                id INTEGER PRIMARY KEY CHECK (id = 1), practice_id TEXT
            );
            -- 删除任务时不保留正文，只保留不可重复分配的 ID。
            CREATE TABLE IF NOT EXISTS used_ids (
                kind TEXT, identifier TEXT, PRIMARY KEY(kind, identifier)
            );
            -- 替换来源后仍记录历史副本，直至最后一个使用者删除任务。
            CREATE TABLE IF NOT EXISTS uploads (
                task_id TEXT, path TEXT, PRIMARY KEY(task_id, path)
            );
            CREATE TABLE IF NOT EXISTS evidence_notes (
                task_id TEXT NOT NULL, evidence_id TEXT NOT NULL,
                note TEXT NOT NULL, PRIMARY KEY(task_id, evidence_id)
            );
            CREATE TABLE IF NOT EXISTS writing_context (
                task_id TEXT NOT NULL, draft_id TEXT NOT NULL,
                intent TEXT NOT NULL, instructions TEXT NOT NULL, PRIMARY KEY(task_id, draft_id)
            );
            CREATE TABLE IF NOT EXISTS paper_annotations (
                annotation_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, paper_id TEXT NOT NULL,
                paper_version INTEGER NOT NULL, page INTEGER NOT NULL,
                text TEXT NOT NULL, note TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS paper_annotation_scope ON paper_annotations (task_id, paper_id);

        """)
    _path = path


def list_tasks() -> list[tuple[str, str]]:
    with _connect(_path) as conn:
        return conn.execute("SELECT task_id, name FROM tasks ORDER BY rowid DESC").fetchall()


def guide_state() -> tuple[bool, str | None]:
    """本机是否已看过欢迎提示，以及可继续的练习。与论文和审批快照分开。"""
    with _connect(_path) as conn:
        row = conn.execute("SELECT practice_id FROM onboarding WHERE id=1").fetchone()
    return (True, row[0]) if row else (False, None)


def dismiss_guide() -> None:
    with _connect(_path, write=True) as conn:
        conn.execute("INSERT OR IGNORE INTO onboarding(id) VALUES (1)")


def decode_task(data: dict) -> Task:
    fields = data.copy()
    for key, cls in (("overviews", Overview), ("papers", Paper), ("evidence", Evidence),
                     ("consents", Consent), ("approvals", Approval)):
        fields[key] = [cls(**item) for item in fields.get(key, [])]
    fields["drafts"] = [
        Draft(**{**d, "evidence_ids": tuple(d["evidence_ids"]),
                 "required_papers": tuple(d.get("required_papers", ())),
                 "checks": tuple(ClaimCheck(**{**c, "evidence_ids": tuple(c["evidence_ids"])})
                                 for c in d.get("checks", ()))})
        for d in fields.get("drafts", [])]
    return Task(**fields)


def _read(conn: sqlite3.Connection, task_id: str) -> Task:
    row = conn.execute("SELECT snapshot FROM tasks WHERE task_id=?", (task_id,)).fetchone()
    if not row:
        raise KeyError(task_id)
    try:
        return decode_task(json.loads(row[0]))
    except (KeyError, ValueError, TypeError) as exc:
        raise RuntimeError("任务快照损坏，请从备份恢复。") from exc


def load_task(task_id: str) -> Task:
    with _connect(_path) as conn:
        return _read(conn, task_id)


def evidence_notes(task_id: str | None = None) -> dict[tuple[str, str], str]:
    """Private local notes stay outside provenance, consent and exported snapshots."""
    with _connect(_path) as conn:
        if task_id is None:
            rows = conn.execute("SELECT task_id, evidence_id, note FROM evidence_notes").fetchall()
        else:
            rows = conn.execute("SELECT task_id, evidence_id, note FROM evidence_notes WHERE task_id=?",
                                (task_id,)).fetchall()
    return {(tid, eid): note for tid, eid, note in rows}


def save_evidence_note(task_id: str, evidence_id: str, note: str, *, expected: str) -> None:
    if not isinstance(note, str) or len(note) > 1200:
        raise ValueError("备注最多 1200 字。")
    note = note.strip()
    with _connect(_path, write=True) as conn:
        task = _read(conn, task_id)
        if not any(e.evidence_id == evidence_id for e in task.evidence):
            raise ValueError("原文证据已不存在。")
        row = conn.execute("SELECT note FROM evidence_notes WHERE task_id=? AND evidence_id=?",
                           (task_id, evidence_id)).fetchone()
        if (row[0] if row else "") != expected:
            raise RuntimeError("这条备注已在其他窗口修改，请刷新后再编辑。")
        if note:
            conn.execute("""
                INSERT INTO evidence_notes (task_id, evidence_id, note) VALUES (?, ?, ?)
                ON CONFLICT(task_id, evidence_id) DO UPDATE SET note=excluded.note
            """, (task_id, evidence_id, note))
        else:
            conn.execute("DELETE FROM evidence_notes WHERE task_id=? AND evidence_id=?", (task_id, evidence_id))


def source_path(relative: str) -> Path:
    """只接受两个项目子目录内的 PDF，拒绝越界和重定向路径。"""
    name = Path(relative)
    path = ROOT / name
    if (name.anchor or ".." in name.parts or name.suffix.lower() != ".pdf"
            or path.resolve() != path
            or not (path.is_relative_to(DATA_DIR / "uploads") or
                    path.is_relative_to(ROOT / "samples" / "papers"))):
        raise ValueError("PDF 路径必须位于本地上传目录或演示论文目录。")
    return path


def _write(conn: sqlite3.Connection, task: Task, old: Task | None) -> Task:
    if type(task.revision) is not int or task.revision != (old.revision if old else 0):
        raise RuntimeError("任务版本冲突，请重新打开任务后再保存。")
    ids = record_ids(task)
    saved = validate_snapshot(task, old or Task(task.task_id, task.name, task.mode))
    saved = replace(saved, revision=task.revision + 1)
    try:
        conn.executemany("INSERT INTO used_ids VALUES (?, ?)", ids - (record_ids(old) if old else set()))
    except sqlite3.IntegrityError as exc:
        raise ValueError("ID 已被其他任务使用或已停用。") from exc
    for paper in saved.papers:
        if paper.pdf_path:
            path = source_path(paper.pdf_path)
            if path.is_relative_to(DATA_DIR / "uploads"):
                conn.execute("INSERT OR IGNORE INTO uploads VALUES (?, ?)",
                             (task.task_id, path.relative_to(ROOT).as_posix()))
    conn.execute("""
        INSERT INTO tasks VALUES (?, ?, ?)
        ON CONFLICT(task_id) DO UPDATE SET name=excluded.name, snapshot=excluded.snapshot
    """, (saved.task_id, saved.name, json.dumps(asdict(saved), ensure_ascii=False)))
    if old:
        current_ids = {item.evidence_id for item in saved.evidence}
        conn.executemany("DELETE FROM evidence_notes WHERE task_id=? AND evidence_id=?",
                         ((task.task_id, item.evidence_id) for item in old.evidence
                          if item.evidence_id not in current_ids))
    return saved


def writing_context(task_id: str, draft_id: str) -> tuple[str, list[str]]:
    """Local revision context. It is not part of reference or export data."""
    with _connect(_path) as conn:
        row = conn.execute("SELECT intent,instructions FROM writing_context WHERE task_id=? AND draft_id=?",
                           (task_id, draft_id)).fetchone()
    if row is None:
        return "", []
    try:
        instructions = json.loads(row[1])
    except (ValueError, TypeError):
        return row[0], []
    return row[0], [item for item in instructions if isinstance(item, str)] if isinstance(instructions, list) else []


def save_task(task: Task, *, context: tuple[str, str, list[str]] | None = None) -> Task:
    with _connect(_path, write=True) as conn:
        try:
            old = _read(conn, task.task_id)
        except KeyError:
            if task.revision != 0:
                raise
            old = None
        saved = _write(conn, task, old)
        if context is not None:
            draft_id, intent, instructions = context
            if not any(d.draft_id == draft_id for d in saved.drafts):
                raise ValueError("无法保存上下文：找不到对应草稿。")
            conn.execute("""INSERT INTO writing_context VALUES (?, ?, ?, ?)
                ON CONFLICT(task_id,draft_id) DO UPDATE SET intent=excluded.intent, instructions=excluded.instructions
            """, (saved.task_id, draft_id, intent, json.dumps(instructions, ensure_ascii=False)))
        return saved


def save_practice(task: Task) -> Task:
    """首次启动才创建练习；并发打开时不重复写入 PDF 和任务。"""
    if task.mode != "mock" or task.revision:
        raise ValueError("新手练习需要独立的模拟任务。")
    with _connect(_path, write=True) as conn:
        if conn.execute("SELECT 1 FROM onboarding WHERE practice_id IS NOT NULL").fetchone():
            raise RuntimeError("已有练习，请重新打开新手引导继续。")
        saved = _write(conn, task, None)
        conn.execute("INSERT OR REPLACE INTO onboarding VALUES (1, ?)", (task.task_id,))
        return saved


def update_task(task_id: str, change: Callable[[Task], Task]) -> Task:
    """在同一写事务中重读、检查、提交。change 不得联网或嵌套保存。"""
    with _connect(_path, write=True) as conn:
        old = _read(conn, task_id)
        updated = change(deepcopy(old))
        if updated.task_id != task_id:
            raise ValueError("事务不能切换任务。")
        return _write(conn, updated, old)


def delete_task(task_id: str) -> None:
    """仅删数据库记录。页面删除请用 task_manager.remove_task。"""
    _delete(task_id)


def _delete(task_id: str) -> list[str]:
    with _connect(_path, write=True) as conn:
        if not conn.execute("DELETE FROM tasks WHERE task_id=?", (task_id,)).rowcount:
            raise KeyError(task_id)
        paths = [row[0] for row in conn.execute("SELECT path FROM uploads WHERE task_id=?", (task_id,))]
        conn.execute("DELETE FROM uploads WHERE task_id=?", (task_id,))
        conn.execute("DELETE FROM evidence_notes WHERE task_id=?", (task_id,))
        conn.execute("DELETE FROM writing_context WHERE task_id=?", (task_id,))
        conn.execute("UPDATE onboarding SET practice_id=NULL WHERE practice_id=?", (task_id,))
        conn.execute("DELETE FROM paper_annotations WHERE task_id=?", (task_id,))
        return paths


def delete_with_uploads(task_id: str) -> None:
    # 先提交删除。清理时再次持有写锁，避免删除其他任务正在使用的文件。
    candidates = _delete(task_id)
    with _connect(_path, write=True) as conn:
        shared = {Path(row[0]) for row in conn.execute("SELECT path FROM uploads")}
        for relative in candidates:
            if Path(relative) in shared:
                continue
            path = source_path(relative)
            if path.is_relative_to(DATA_DIR / "uploads"):
                path.unlink(missing_ok=True)
