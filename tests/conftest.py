"""所有页面测试共用临时数据库，禁止测试读写本机演示任务。"""

import pytest

from core import config, database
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
