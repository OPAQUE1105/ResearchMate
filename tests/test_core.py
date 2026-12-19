from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
import json
from threading import Barrier

import pytest

from core import config, database as db, rehearsal, task_manager as tm
from core.models import Approval, Consent, Draft, Evidence, Paper, Task


def test_settings_do_not_export_other_environment_values(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    (tmp_path / ".env").write_text("QWEN_MODEL=test\nQWEN_API_KEY=file\nOPENALEX_API_KEY= \nOTHER=a")
    monkeypatch.setenv("QWEN_API_KEY", " env ")
    for name in ("QWEN_MODEL", "OPENALEX_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert config.load_settings() == {"QWEN_MODEL": "test", "QWEN_API_KEY": "env"}
    (tmp_path / ".env").unlink()
    assert config.load_settings() == {"QWEN_API_KEY": "env"}


def test_create_isolate_rename_reopen_and_confirm_delete(local_store):
    with pytest.raises(ValueError):
        tm.create_task("   ")
    with pytest.raises(ValueError):
        tm.create_task("bad", mode="other")
    first = tm.create_task("   同名 ", mode="live")
    second = tm.create_task("同名")
    assert first.task_id != second.task_id
    assert (first.name, first.revision, first.mode) == ("同名", 1, "live")
    saved = db.save_task(replace(first, name="O'Brien"))
    assert saved.revision == 2
    db.init_db(local_store)
    assert set(db.list_tasks()) == {(first.task_id, "O'Brien"), (second.task_id, "同名")}
    with pytest.raises(PermissionError):
        tm.remove_task(first.task_id, confirmed=False)
    assert tm.open_task(first.task_id) == saved
    tm.remove_task(first.task_id, confirmed=True)
    with pytest.raises(KeyError):
        db.load_task(first.task_id)
    with pytest.raises(KeyError):
        db.save_task(saved)
    with pytest.raises(ValueError):
        db.save_task(replace(saved, revision=0))
    assert tm.open_task(second.task_id) == second


def _sample():
    return db.decode_task(json.loads(config.DEMO_FILE.read_text(encoding="utf-8")))


def test_sample_and_record_ownership(local_store):
    sample = _sample()
    task = db.save_task(sample)
    assert sample.revision == 0 and task.revision == 1
    assert db.load_task(task.task_id) == task
    assert isinstance(db.load_task(task.task_id).drafts[0].evidence_ids, tuple)
    task.drafts.clear()
    assert db.load_task(task.task_id).drafts
    second = tm.create_task("other")
    for bad in (
        replace(second, papers=sample.papers),
        replace(second, evidence=sample.evidence),
        replace(second, drafts=sample.drafts),
        replace(second, consents=[Consent(task.task_id, "req", "test")]),
        replace(second, approvals=[Approval(task.task_id, "stamp")]),
        replace(second, papers=[Paper("A", "X", paper_id="p")] * 2),
        replace(second, papers=[Paper("A", "X", paper_id="")]),
        replace(second, mode="live"),
    ):
        with pytest.raises(ValueError):
            db.save_task(bad)
    assert db.load_task(second.task_id) == second


def test_bad_versions_and_broken_links_rollback(local_store):
    task = db.save_task(_sample())
    paper, item, draft = task.papers[0], task.evidence[0], task.drafts[0]
    for bad in (
        replace(task, evidence=[replace(item, text="changed")]),
        replace(task, evidence=[replace(item, evidence_id="new", page=0)]),
        replace(task, evidence=[replace(item, evidence_id="new", paper_version=2)]),
        replace(task, papers=[replace(paper, title="changed")]),
        replace(task, drafts=[replace(draft, claim="changed")]),
        replace(task, drafts=[replace(draft, version=2, evidence_ids=("unknown",))]),
        replace(task, drafts=[replace(draft, status="approved")]),
        replace(task, approvals=[Approval(task.task_id, "stamp", "unknown", 3)]),
    ):
        with pytest.raises((ValueError, RuntimeError)):
            db.save_task(bad)
    assert db.load_task(task.task_id) == task
    new = db.save_task(replace(task, papers=[replace(paper, version=2)]))
    assert new.evidence == task.evidence
    with pytest.raises(RuntimeError):
        db.save_task(task)


def test_concurrent_consent_consumption_and_stale_rollback(local_store):
    task = tm.create_task("request", mode="live")
    pending = Consent(task.task_id, "r", "fingerprint")
    task = db.save_task(replace(task, consents=[pending]))
    allowed = replace(pending, status="allowed")
    task = db.save_task(replace(task, consents=[allowed]))
    barrier = Barrier(2)

    def consume(latest):
        if latest.consents != [allowed]:
            raise PermissionError
        latest.consents[0] = replace(allowed, status="consumed")
        return latest

    def attempt():
        barrier.wait()
        try:
            db.update_task(task.task_id, consume)
            return True
        except PermissionError:
            return False

    with ThreadPoolExecutor(2) as pool:
        results = [pool.submit(attempt) for _ in range(2)]
    assert sum(f.result() for f in results) == 1
    latest = db.load_task(task.task_id)
    assert latest.consents[0].status == "consumed" and latest.revision == task.revision + 1
    for bad in (task, replace(latest, consents=[]), replace(latest, consents=[allowed]),
                replace(latest, consents=[replace(latest.consents[0], request_hash="new")])):
        with pytest.raises(RuntimeError):
            db.save_task(bad)
    assert db.load_task(task.task_id) == latest


@pytest.mark.parametrize("decision", ["denied", "revoked"])
def test_cancel_is_terminal(local_store, decision):
    task = tm.create_task("request", mode="live")
    consent = Consent(task.task_id, "r", "fingerprint")
    task = db.save_task(replace(task, consents=[consent]))
    task = db.save_task(replace(task, consents=[replace(consent, status=decision)]))
    with pytest.raises(RuntimeError):
        db.save_task(replace(task, consents=[replace(consent, status="allowed")]))


def test_missing_modified_shared_and_historical_files(local_store):
    task = rehearsal.create_sample()
    paper = task.papers[0]
    path = db.source_path(paper.pdf_path)
    other = tm.create_task("shared")
    db.save_task(replace(other, papers=[replace(paper, paper_id="other-paper")]))
    content = path.read_bytes()
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="已改变"):
        tm.open_task(task.task_id)
    path.unlink()
    with pytest.raises(ValueError, match="找不到"):
        tm.open_task(task.task_id)
    path.write_bytes(content)
    second = path.with_name("revision.pdf")
    second.write_bytes(content)
    updated = replace(paper, version=2, pdf_path="data/uploads/revision.pdf")
    db.save_task(replace(task, papers=[updated]))
    tm.remove_task(task.task_id, confirmed=True)
    assert path.exists() and not second.exists()
    tm.remove_task(other.task_id, confirmed=True)
    assert not path.exists()


@pytest.mark.parametrize("bad", ["../outside.pdf", "data/uploads/../other.pdf", "data/uploads/.gitkeep",
                                 "data/researchmate.sqlite3", "other/file.pdf"])
def test_paths_cannot_escape_managed_folders(local_store, bad):
    with pytest.raises(ValueError):
        db.save_task(Task("unsafe", "test", papers=[Paper("A", "X", paper_id="P", pdf_path=bad, sha256="x")]))
    assert db.list_tasks() == []


def test_stale_sources_only_invalidate_affected_approvals(local_store):
    task = tm.create_task("two")
    for key in ("a", "b"):
        task.papers.append(Paper(key, "X", paper_id=key))
        task.evidence.append(Evidence(key, key, 1, None, "example", source="abstract"))
        task.drafts.append(Draft(key, 1, "claim", (key,), status="approved"))
        task.approvals.append(Approval(task.task_id, key, key, 1))
    task.approvals.append(Approval(task.task_id, "final"))
    task = db.save_task(task)
    changed = deepcopy(task)
    changed.papers[0] = replace(task.papers[0], title="new", version=2)
    updated = db.save_task(changed)
    assert updated.approvals == [task.approvals[1]]
    assert [d.status for d in updated.drafts] == ["pending", "approved"]
