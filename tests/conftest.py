"""所有页面测试共用临时数据库，禁止测试读写本机演示任务。"""

from dataclasses import replace

import pytest

from core import claims, config, database
from literature import pdf_parser


@pytest.fixture
def local_store(tmp_path, monkeypatch):
    path = tmp_path / "data" / "test.sqlite3"
    init = database.init_db
    monkeypatch.setattr(database, "_path", path)
    monkeypatch.setattr(database, "init_db", lambda path=path: init(path))
    for module in (database, pdf_parser):
        monkeypatch.setattr(module, "ROOT", tmp_path)
        monkeypatch.setattr(module, "DATA_DIR", path.parent)
    monkeypatch.setattr(config, "DATA_DIR", path.parent)
    init(path)
    return path


def mark_supported(task, draft_id):
    draft = next(d for d in task.drafts if d.draft_id == draft_id)
    return claims.assign_checks(task, draft_id, [replace(p, support="full")
                                                for p in claims.checks_for(draft)])


def select_supported(app):
    choices = [r for r in app.radio if r.label == "原文支持程度" and not r.disabled]
    assert choices
    for widget in choices:
        widget.set_value("full")
    app.run()
    assert not app.exception and not app.error
