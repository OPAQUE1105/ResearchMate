from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from unittest.mock import ANY, Mock

import pymupdf
import pytest
import requests
from streamlit.testing.v1 import AppTest

from core import database
from core.config import ROOT
from core.models import Metadata, Paper, Task
from literature import crossref, open_pdf, openalex, pdf_parser
from literature.evidence import (
    DuplicateEvidenceError,
    create_abstract_evidence,
    create_evidence,
    distinct_evidence,
    resolve_evidence,
)


def _write_pdf(path: Path, pages: list[str]) -> None:
    with pymupdf.open() as document:
        for text in pages:
            page = document.new_page()
            if text:
                page.insert_text((72, 72), text)
        document.save(path)


@pytest.fixture
def source_task(tmp_path, monkeypatch):
    monkeypatch.setattr(pdf_parser, "ROOT", tmp_path)
    path = tmp_path / "paper.pdf"
    _write_pdf(path, ["First page has its own result.", "", "A ball falls to the ground."])
    paper = Paper(
        title="Example paper",
        author="Example author",
        paper_id="P1",
        pdf_path=path.name,
        sha256=sha256(path.read_bytes()).hexdigest(),
    )
    return path, Task("T1", "Example task", papers=[paper])


def test_extract_pages_preserves_physical_page_numbers(source_task):
    path, _ = source_task
    pages = pdf_parser.extract_pages(path)

    assert list(pages) == [1, 2, 3]
    assert pages[2].strip() == ""
    assert "A ball falls to the ground." in pages[3]


def test_extract_pages_rejects_a_pdf_without_text(tmp_path):
    path = tmp_path / "blank.pdf"
    _write_pdf(path, [""])

    with pytest.raises(ValueError, match="没有可提取的文本"):
        pdf_parser.extract_pages(path)


def test_saved_evidence_resolves_to_the_exact_page(source_task):
    _, task = source_task
    item = create_evidence(task, "P1", 3, "A ball falls\nto the ground.")
    task.evidence.append(item)

    assert item.page == 3
    assert item.text == "A ball falls\nto the ground."
    assert resolve_evidence(task, item.evidence_id) == (task.papers[0], item)
    with pytest.raises(ValueError, match="找不到"):
        create_evidence(task, "P1", 1, item.text)
    with pytest.raises(ValueError, match="页码无效"):
        create_evidence(task, "P1", 0, item.text)
    with pytest.raises(KeyError):
        resolve_evidence(Task("T2", "Another task"), item.evidence_id)


def test_evidence_rejects_replaced_source_version(source_task):
    _, task = source_task
    item = create_evidence(task, "P1", 3, "A ball falls to the ground.")
    task.evidence.append(item)
    task.papers[0] = replace(task.papers[0], version=2)

    with pytest.raises(ValueError, match="论文版本已变更"):
        resolve_evidence(task, item.evidence_id)


def test_evidence_is_unique_by_source_version_page_and_normalized_text(source_task):
    path, task = source_task
    text = "A ball falls to the ground."
    repeated_source = path.with_name("repeated.pdf")
    _write_pdf(repeated_source, [text, text])
    paper = replace(
        task.papers[0], pdf_path=repeated_source.name,
        sha256=sha256(repeated_source.read_bytes()).hexdigest(),
    )
    task.papers[:] = [paper, replace(paper, paper_id="P2")]

    first = create_evidence(task, "P1", 1, text)
    task.evidence.append(first)
    with pytest.raises(DuplicateEvidenceError, match="这条证据已保存"):
        create_evidence(task, "P1", 1, " A ball  falls\nto the ground. ")

    another_page = create_evidence(task, "P1", 2, text)
    another_paper = create_evidence(task, "P2", 1, text)
    task.papers[0] = replace(paper, version=2)
    another_version = create_evidence(task, "P1", 1, text)
    historical_duplicate = replace(first, evidence_id="older-reference", text="A ball\nfalls to the ground.")
    task.evidence.extend([historical_duplicate, another_page, another_paper, another_version])
    assert distinct_evidence(task.evidence) == [first, another_page, another_paper, another_version]
    assert historical_duplicate in task.evidence


def test_evidence_rejects_a_pdf_modified_on_disk(source_task):
    path, task = source_task
    item = create_evidence(task, "P1", 3, "A ball falls to the ground.")
    task.evidence.append(item)
    with path.open("ab") as stream:
        stream.write(b"\n% modified after the excerpt was saved\n")

    with pytest.raises(ValueError, match="PDF 文件已变更"):
        resolve_evidence(task, item.evidence_id)


def test_abstract_evidence_has_no_pdf_page(source_task):
    _, task = source_task
    item = create_abstract_evidence(task, "P1", "Verified abstract text.", "Verified abstract text.")
    task.evidence.append(item)

    assert item.page is None
    assert item.source == "abstract"
    assert resolve_evidence(task, item.evidence_id) == (task.papers[0], item)


def test_import_manages_a_copy_and_keeps_the_source_file(source_task, monkeypatch):
    source, _ = source_task
    monkeypatch.setattr(pdf_parser, "DATA_DIR", source.parent / "data")
    task = Task("T2", "Import test")
    metadata = Metadata("Test paper", "Example author", 2026)

    paper = pdf_parser.import_paper(task, metadata, source)
    managed = source.parent / paper.pdf_path

    assert managed.parent == source.parent / "data" / "uploads"
    assert managed != source
    assert managed.read_bytes() == source.read_bytes()
    assert "A ball falls to the ground." in pdf_parser.read_paper_page(paper, 3)
    task.papers.append(paper)
    with pytest.raises(ValueError, match="已在当前任务"):
        pdf_parser.import_paper(task, metadata, source)
    assert list(managed.parent.iterdir()) == [managed]


def test_openalex_maps_search_results_and_uses_an_optional_local_key(monkeypatch, tmp_path):
    monkeypatch.setattr(openalex, "ROOT", tmp_path)
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    response = Mock(status_code=200)
    response.json.return_value = {"results": [{
        "display_name": "A searchable paper", "publication_year": 2026,
        "doi": "https://doi.org/10.1234/FOUND", "id": "https://openalex.org/W1",
        "authorships": [{"author": {"display_name": "Ada Example"}}],
        "primary_location": None, "biblio": {"first_page": "1", "last_page": "4"},
    }]}
    get = Mock(return_value=response)
    monkeypatch.setattr(openalex.requests, "get", get)
    first = openalex.search_papers("A searchable paper", limit=3)[0]

    assert first == Metadata("A searchable paper", "Ada Example", 2026, "10.1234/found",
                             url="https://openalex.org/W1", pages="1–4")
    assert get.call_args.kwargs["headers"] == {}
    (tmp_path / ".env").write_text("OPENALEX_API_KEY=local-test-key\n", encoding="utf-8")
    openalex.search_papers("A searchable paper", limit=3)
    assert get.call_args.kwargs["headers"] == {"Authorization": "Bearer local-test-key"}
    assert get.call_args.kwargs["params"]["per_page"] == 3
    assert "api_key" not in get.call_args.kwargs["params"]
    assert not get.call_args.kwargs["allow_redirects"]


def test_search_abstract_and_open_locations(monkeypatch):
    first = {"is_oa": True, "pdf_url": "https://journal.example/paper"}
    response = Mock(status_code=200)
    response.json.return_value = {"results": [{
        "display_name": "Test",
        "abstract_inverted_index": {"words.": [3], "Repeated": [0, 2], "words": [1], "bad": [-1, None]},
        "best_oa_location": first,
        "primary_location": {"is_oa": False, "pdf_url": "https://example.org/paywall.pdf"},
        "locations": [
            {"is_oa": True, "landing_page_url": "https://example.org/landing"},
            {"is_oa": True, "pdf_url": "http://example.org/insecure"},
            {"is_oa": True, "pdf_url": "https://archive.example/paper"}, first,
        ],
    }]}
    get = Mock(return_value=response)
    monkeypatch.setattr(openalex.requests, "get", get)
    record = openalex.search_papers("topic")[0]
    assert record.abstract == "Repeated words Repeated words."
    assert record.pdf_urls == ("https://journal.example/paper", "https://archive.example/paper")
    assert "abstract_inverted_index" in get.call_args.kwargs["params"]["select"]
    get.assert_called_once()


@pytest.mark.parametrize("existing", [False, True])
def test_search_preview_and_get_pdf(source_task, local_store, monkeypatch, existing):
    source, _ = source_task
    record = openalex.SearchResult("Open paper", "Ada", doi="10.1234/test",
                                   abstract="Study <A> & B.", pdf_urls=("https://journal.example/pdf",))
    search = Mock(return_value=[Metadata("Other paper", "Ada"), record])
    fetch = Mock(return_value=source.read_bytes())
    monkeypatch.setattr(openalex, "search_papers", search)
    monkeypatch.setattr(open_pdf, "download_open_pdf", fetch)
    if existing:
        original = Paper("Edited title", "Ada", doi="10.1234/test", paper_id="P1")
        database.save_task(Task("T1", "Test", papers=[original]))
    app = AppTest.from_file(ROOT / "app.py", default_timeout=10).run()
    app.button(key="workspace-nav:sources").click().run()
    app.text_input[0].set_value("topic")
    next(b for b in app.button if b.label == "搜索 OpenAlex").click().run()
    assert any("暂未提供" in c.value for c in app.caption)
    assert not any("获取 PDF" in b.label for b in app.button)
    next(box for box in app.selectbox if box.label == "检索结果").select_index(1).run()
    assert any("Study &lt;A&gt; &amp; B." in h.proto.body for h in app.get("html"))
    fetch.assert_not_called()
    action = "一键获取 PDF" if existing else "获取 PDF 并加入文献库"
    next(b for b in app.button if b.label == action).click().run()
    assert not app.exception and not app.error
    search.assert_called_once_with("topic")
    fetch.assert_called_once_with(record.pdf_urls, progress=ANY)
    paper, = database.load_task(app.session_state["current_task"]).papers
    assert paper.pdf_path and paper.version == (2 if existing else 1)
    assert not hasattr(paper, "pdf_urls")
    if existing:
        assert paper.title == "Edited title" and paper.paper_id == "P1"
    assert not any("获取 PDF" in b.label for b in app.button)
    next(b for b in app.button if b.label == "打开").click().run()
    assert "First page has its own result." in app.code[0].value


def test_failed_pdf_does_not_create_paper(local_store, monkeypatch):
    record = openalex.SearchResult("Title", "Ada", doi="10.1234/oa", pdf_urls=("https://a.example/pdf",))
    monkeypatch.setattr(openalex, "search_papers", Mock(return_value=[record]))
    monkeypatch.setattr(open_pdf, "download_open_pdf", Mock(side_effect=RuntimeError("下载失败。")))
    app = AppTest.from_file(ROOT / "app.py", default_timeout=10).run()
    app.button(key="workspace-nav:sources").click().run()
    app.text_input[0].set_value("topic")
    next(b for b in app.button if b.label == "搜索 OpenAlex").click().run()
    next(b for b in app.button if b.label == "获取 PDF 并加入文献库").click().run()
    assert not app.exception and "附加本地 PDF" in app.error[0].value
    assert not database.load_task(app.session_state["current_task"]).papers
    next(b for b in app.button if b.label == "仅保存书目").click().run()
    paper, = database.load_task(app.session_state["current_task"]).papers
    assert not paper.pdf_path and app.file_uploader[0].label == "附加本地 PDF"


def test_crossref_maps_registered_doi_and_reports_missing_records(monkeypatch):
    response = Mock(status_code=200)
    response.json.return_value = {"message": {
        "DOI": "10.1234/found", "title": ["Registered title"],
        "author": [{"family": "Example", "given": "Ada"}],
        "published": {"date-parts": [[2026, 5]]}, "container-title": ["Journal"],
    }}
    get = Mock(return_value=response)
    monkeypatch.setattr(crossref.requests, "get", get)
    assert crossref.lookup_doi("https://doi.org/10.1234/FOUND") == Metadata(
        "Registered title", "Example, Ada", 2026, "10.1234/found", "Journal", "https://doi.org/10.1234/found"
    )
    assert get.call_args.args[0].endswith("/10.1234%2Ffound")
    response.status_code = 404
    assert crossref.lookup_doi("10.1234/found") is None
    get.side_effect = requests.Timeout("raw transport detail")
    with pytest.raises(RuntimeError, match="无法连接 Crossref") as error:
        crossref.lookup_doi("10.1234/found")
    assert "raw transport detail" not in str(error.value)


def test_pdf_metadata_suggestions_are_local_and_read_only(tmp_path):
    path = tmp_path / "known.pdf"
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((72, 72), "doi: 10.1234/LOCAL\nPublished: April 2026")
        document.set_metadata({"title": "Embedded Title", "author": "Ada Example"})
        document.save(path)
    content = path.read_bytes()
    assert pdf_parser.suggest_pdf_metadata(content) == Metadata(
        "Embedded Title", "Ada Example", 2026, "10.1234/local"
    )
    assert path.read_bytes() == content


def test_replacing_pdf_preserves_the_old_file_and_invalidates_old_evidence(source_task, monkeypatch):
    source, task = source_task
    monkeypatch.setattr(pdf_parser, "DATA_DIR", source.parent / "data")
    paper = task.papers[0]
    item = create_evidence(task, paper.paper_id, 1, "First page has its own result.")
    task.evidence.append(item)
    new_source = source.with_name("replacement.pdf")
    _write_pdf(new_source, ["This is the replacement PDF."])

    metadata = Metadata("Updated title", "Ada Example", 2026)
    changed_title = pdf_parser.replace_paper(paper, metadata)
    assert changed_title.pdf_path == paper.pdf_path and changed_title.version == 2
    updated = pdf_parser.replace_paper(changed_title, metadata, new_source)
    assert updated.version == 3 and updated.paper_id == paper.paper_id
    assert updated.pdf_path != paper.pdf_path and source.is_file()
    task.papers[0] = updated
    assert "replacement PDF" in pdf_parser.read_paper_page(updated, 1)
    with pytest.raises(ValueError, match="论文版本已变更"):
        resolve_evidence(task, item.evidence_id)


def test_literature_search_add_verify_and_attach_through_the_page(source_task, monkeypatch, local_store):
    source, _ = source_task
    monkeypatch.setattr(pdf_parser, "DATA_DIR", source.parent / "data")
    result = Metadata("Search title", "Ada Example", doi="10.1234/found")
    verified = Metadata("Registered title", "Example, Ada", 2026, "10.1234/found", "Journal")
    search = Mock(return_value=[result])
    lookup = Mock(return_value=verified)
    monkeypatch.setattr(openalex, "search_papers", search)
    monkeypatch.setattr(crossref, "lookup_doi", lookup)

    app = AppTest.from_file(ROOT / "app.py", default_timeout=10).run()
    app.button(key="workspace-nav:sources").click().run()
    app.text_input[0].set_value("A searchable paper")
    next(button for button in app.button if button.label == "搜索 OpenAlex").click().run()
    next(button for button in app.button if button.label == "加入文献库").click().run()
    next(button for button in app.button if button.label == "核对 DOI").click().run()
    assert next(field for field in app.text_input if field.label == "题名").value == "Search title"
    next(button for button in app.button if button.label == "采用 Crossref 书目").click().run()
    assert next(field for field in app.text_input if field.label == "题名").value == "Registered title"
    assert not app.warning

    app.file_uploader[0].set_value((source.name, source.read_bytes(), "application/pdf")).run()
    next(button for button in app.button if button.label == "保存文献").click().run()
    assert not app.exception and not app.error
    saved = database.load_task(app.session_state["current_task"]).papers
    assert len(saved) == 1 and saved[0].version == 2 and saved[0].pdf_path
    assert saved[0].title == "Registered title" and saved[0].venue == "Journal"
    search.assert_called_once_with("A searchable paper")
    lookup.assert_called_once_with("10.1234/found")
    next(button for button in app.button if button.label == "打开").click().run()
    assert "First page has its own result." in app.code[0].value


def test_literature_page_import_save_and_return_to_evidence(source_task, monkeypatch, local_store):
    source, _ = source_task
    monkeypatch.setattr(pdf_parser, "DATA_DIR", source.parent / "data")
    monkeypatch.setattr(openalex, "search_papers", Mock(side_effect=RuntimeError("无法连接 OpenAlex。")))
    page = AppTest.from_file(ROOT / "app.py", default_timeout=10).run()
    page.button(key="workspace-nav:sources").click().run()
    page.text_input[0].set_value("Example paper")
    next(button for button in page.button if button.label == "搜索 OpenAlex").click().run()
    assert any("无法连接 OpenAlex" in message.value for message in page.error)

    page.file_uploader[0].set_value((source.name, source.read_bytes(), "application/pdf")).run()
    next(button for button in page.button if button.label == "导入 PDF").click().run()
    assert not page.exception
    assert not page.error
    next(button for button in page.button if button.label == "打开").click().run()
    assert page.selectbox[0].value

    page.number_input[0].set_value(3).run()
    next(area for area in page.text_area if area.label == "选取的原文").set_value(
        "A ball falls to the ground."
    )
    next(button for button in page.button if button.label == "保存证据").click().run()
    assert not page.exception
    assert not page.error
    assert any("当前标记" in h.value for h in page.markdown)
    first_jump = next(button for button in page.button if button.label == "回到画线处").key

    next(field for field in page.text_area if field.label == "选取的原文").set_value("A ball\nfalls to the ground.")
    next(button for button in page.button if button.label == "保存证据").click().run()
    assert sum(button.label == "回到画线处" for button in page.button) == 1

    page.number_input[0].set_value(1).run()
    next(field for field in page.text_area if field.label == "选取的原文").set_value("First page has its own result.")
    next(button for button in page.button if button.label == "保存证据").click().run()
    assert len([box for box in page.selectbox if box.label == "阅读论文"]) == 1
    assert sum(button.label == "回到画线处" for button in page.button) == 2
    folded = next(e for e in page.expander if e.label == "PDF 标记（1 条）")
    assert not folded.proto.expanded
    assert any(b.key == first_jump for b in folded.button)
    next(button for button in page.button if button.key == first_jump).click().run()
    assert not page.exception
    assert not page.error
    assert page.number_input[0].value == 3
    assert "A ball falls to the ground." in page.code[0].value
    assert page.get("component_instance")
    page.segmented_control[0].set_value("全部摘录").run()
    assert not page.number_input
    assert page.segmented_control[0].options == ["文献库", "摘录库"]
    page.segmented_control[0].set_value("文献库").run()
    next(button for button in page.button if button.label == "打开").click().run()
    assert page.number_input[0].value == 3


def test_literature_reads_saved_records_through_task_database(source_task, monkeypatch, local_store):
    source, task = source_task
    monkeypatch.setattr(pdf_parser, "DATA_DIR", source.parent / "data")
    paper = pdf_parser.import_paper(Task("T1", "Example task"), task.papers[0], source)
    database.save_task(replace(task, papers=[paper]))
    page = AppTest.from_file(ROOT / "app.py", default_timeout=10).run()
    page.button(key="workspace-nav:sources").click().run()
    next(button for button in page.button if button.label == "打开").click().run()

    assert not page.exception
    assert not page.error
    assert "First page has its own result." in page.code[0].value
    assert not any("本地联调" in item.value for item in page.caption)


def test_excerpt_index_and_original_selection(source_task, monkeypatch, local_store):
    from literature.page import _match_selection
    from literature.evidence import create_evidence

    assert _match_selection("An ofﬁce\nspace.", "office space") == "ofﬁce\nspace"
    source, task = source_task
    monkeypatch.setattr(pdf_parser, "DATA_DIR", source.parent / "data")
    paper = pdf_parser.import_paper(Task("T1", "Example task"), task.papers[0], source)
    task = replace(task, papers=[paper], evidence=[])
    item = create_evidence(task, paper.paper_id, 3, "A ball falls to the ground.")
    database.save_task(replace(task, evidence=[item]))
    database.save_task(Task("Other", "Another task"))
    app = AppTest.from_file(ROOT / "app.py", default_timeout=10).run()
    if app.session_state["workspace_page"] != "文献与摘录":
        app.button(key="workspace-nav:sources").click().run()
    app.segmented_control[0].set_value("全部摘录").run()
    assert not app.number_input
    assert not app.exception
    app.main.text_input[0].set_value("absent")
    next(b for b in app.button if b.label == "搜索").click().run()
    assert not any(b.label == "查看原文" for b in app.button)
    app.main.text_input[0].set_value("ball")
    next(b for b in app.button if b.label == "搜索").click().run()
    next(b for b in app.button if b.label == "查看原文").click().run()
    assert not app.exception and app.session_state["current_task"] == task.task_id
    assert app.number_input[0].value == 3


def test_reading_ai_overview_and_search(source_task, local_store, monkeypatch):
    source, task = source_task
    paper = pdf_parser.import_paper(Task("T1", "Example task"), task.papers[0], source)
    task = database.save_task(replace(task, mode="live", papers=[paper]))
    monkeypatch.setenv("QWEN_API_KEY", "testing")
    monkeypatch.setenv("TONGJI_API_KEY", "testing")
    response = Mock(status_code=200)
    post = Mock(return_value=response)
    monkeypatch.setattr(requests, "post", post)
    app = AppTest.from_file(ROOT / "app.py", default_timeout=15).run()

    def click(label):
        next(b for b in app.button if b.label == label).click().run()
        assert not app.exception and not app.error

    def search(mode):
        method = next(w for w in app.segmented_control if w.label == "搜索方式")
        if method.value != mode:
            method.set_value(mode).run()
        click("搜索")

    click("整理文献")
    click("打开")
    app.main.radio[0].set_value("整篇大意").run()
    post.assert_not_called()
    response.json.return_value = {"choices": [{"finish_reason": "stop", "message": {
        "content": '{"overview":"全文介绍了小球下落。"}'}}]}
    click("生成整篇大意")
    post.assert_not_called()
    click("仅同意本次发送")
    assert "[PDF 3] A ball" in post.call_args.kwargs["json"]["messages"][0]["content"]
    click("采用到编辑框")
    click("保存大意")
    saved = database.load_task(task.task_id)
    assert saved.overviews[0].assisted and not saved.evidence
    app.main.radio[0].set_value("找原句").run()
    next(f for f in app.text_input if f.label == "想找什么原文？").set_value("球落在哪里")
    response.json.return_value = {"choices": [{"finish_reason": "stop", "message": {
        "content": '{"terms":["ball","小球"]}'}}]}
    assert post.call_count == 1
    search("AI")
    assert not any(b.label == "仅同意本次发送" for b in app.button)
    assert post.call_count == 2
    assert "ground" not in post.call_args.kwargs["json"]["messages"][0]["content"]
    click("保存并定位原文")
    assert app.number_input[0].value == 3
    if app.session_state["workspace_page"] != "文献与摘录":
        app.button(key="workspace-nav:sources").click().run()
    app.segmented_control[0].set_value("全部摘录").run()
    assert not app.number_input
    app.main.text_input[0].set_value("掉落的物体")
    search("AI")
    assert not any(b.label == "仅同意本次发送" for b in app.button)
    assert {"编辑大意", "查看原文"} <= {b.label for b in app.button}
    click("编辑大意")
    assert app.text_area[0].value == "全文介绍了小球下落。"
    assert post.call_count == 3
    if app.session_state["workspace_page"] != "文献与摘录":
        app.button(key="workspace-nav:sources").click().run()
    app.segmented_control[0].set_value("全部摘录").run()
    assert not app.number_input
    post.side_effect = requests.ConnectionError("offline")
    app.main.text_input[0].set_value("ball")
    search("AI")
    assert not any(b.label == "仅同意本次发送" for b in app.button)
    assert any(b.label == "查看原文" for b in app.button)
    assert any("AI 暂不可用" in c.value for c in app.caption)
    assert post.call_count == 4
    app.main.text_input[0].set_value("")
    search("本地")
    assert {"编辑大意", "查看原文"} <= {b.label for b in app.button}
    assert post.call_count == 4


def test_pdf_annotation_becomes_evidence_without_losing_its_mark_or_note(source_task, local_store):
    from html import unescape
    import json
    import re
    from literature import annotations

    source, task = source_task
    paper = pdf_parser.import_paper(Task("Temp", "Sample"), task.papers[0], source)
    task = database.save_task(replace(task, papers=[paper]))
    app = AppTest.from_file(ROOT / "app.py", default_timeout=15).run()

    def click(label):
        next(b for b in app.button if b.label == label).click().run()
        assert not app.error and not app.exception

    app.button(key="workspace-nav:sources").click().run()
    click("打开")
    app.number_input[0].set_value(3).run()
    next(t for t in app.text_area if t.label == "选取的原文").set_value("A ball falls to the ground.")
    next(t for t in app.text_input if t.label == "备注（可选）").set_value("个人提示：以后比较运动")
    click("画线并保存批注")
    assert not database.load_task(task.task_id).evidence
    note, = annotations.for_paper(task.task_id, paper.paper_id, paper.version)
    assert note.page == 3 and note.note == "个人提示：以后比较运动"
    target = next(node.value for node in app.html if "data-rm-pdf-target=" in node.value)
    payload = json.loads(unescape(re.search(r'data-rm-pdf-target="([^"]+)"', target)[1]))
    assert not payload["marks"]
    assert payload["page"] == 3 and payload["underlines"][0]["page"] == 3
    assert payload["underlines"][0]["id"] == note.annotation_id
    assert payload["underlines"][0]["marks"]
    assert any("data-rm-active-annotation=" in node.value for node in app.html)
    with pdf_parser.open_paper_pdf(paper) as check:
        assert len(check) == 3
    click("加入证据库")
    item, = database.load_task(task.task_id).evidence
    marked, = annotations.for_paper(task.task_id, paper.paper_id, paper.version)
    assert marked.annotation_id == note.annotation_id and marked.evidence_id == item.evidence_id
    assert item.page == 3 and item.text == note.text
    assert database.evidence_notes(task.task_id)[(task.task_id, item.evidence_id)] == note.note
    click("编辑备注")
    next(t for t in app.text_area if t.label == "备注").set_value("两处共用的备注")
    click("保存备注")
    assert annotations.for_paper(task.task_id, paper.paper_id, paper.version)[0].note == "两处共用的备注"
    click("移出证据库")
    assert not database.load_task(task.task_id).evidence
    marked, = annotations.for_paper(task.task_id, paper.paper_id, paper.version)
    assert marked.annotation_id == note.annotation_id and marked.evidence_id is None
    assert marked.note == "两处共用的备注"
    click("删除画线批注")
    assert not annotations.for_paper(task.task_id, paper.paper_id, paper.version)


def test_pdf_click_resets_sidebar_and_allows_consecutive_underlines(source_task, local_store):
    import json
    from literature import annotations
    from streamlit.components.v2.bidi_component.main import _make_trigger_id

    source, task = source_task
    paper = pdf_parser.import_paper(Task("Temp", "Sample"), task.papers[0], source)
    task = database.save_task(replace(task, papers=[paper]))
    first = annotations.add(task.task_id, paper.paper_id, paper.version, 1,
                            "First page has its own result.", "第一条")
    app = AppTest.from_file(ROOT / "app.py", default_timeout=15).run()
    app.button(key="workspace-nav:sources").click().run()
    next(b for b in app.button if b.label == "打开").click().run()
    import re
    from html import unescape
    marker = next(node.value for node in app.html if "data-rm-pdf-target=" in node.value)
    viewer = json.loads(unescape(re.search(r'data-rm-pdf-target="([^"]+)"', marker)[1]))["id"][0]
    assert viewer.startswith("paper:")

    def event(name, value):
        component = next(e for e in app.get("bidi_component") if "rm-selection" in e.proto.id)
        state = app._tree.get_widget_states()
        entry = state.widgets.add()
        entry.id = _make_trigger_id(component.proto.id, "events")
        entry.json_trigger_value = json.dumps([{"event": name, "value": value}])
        app._run(state)
        assert not app.exception and not app.error

    def active():
        return any("data-rm-active-annotation=" in h.value for h in app.html)

    event("annotation", first.annotation_id)
    assert active()
    event("reader_action", {"type": "clear", "paper": "paper:other"})
    assert active()
    event("reader_action", {"type": "clear", "paper": viewer})
    assert not active()
    event("annotation", first.annotation_id)
    assert active()
    event("reader_action", {"type": "selection", "paper": viewer, "page": 3,
                            "text": "A ball falls to the ground."})
    assert not active()
    assert next(t.value for t in app.text_area if t.label == "选取的原文") == "A ball falls to the ground."
    assert next(t.value for t in app.text_input if t.label == "摘录所在页") == "3"
    next(b for b in app.button if b.label == "画线并保存批注").click().run()
    assert not app.exception and not app.error
    assert active()
    assert not next(t.value for t in app.text_area if t.label == "选取的原文")
    assert [a.page for a in annotations.for_paper(task.task_id, paper.paper_id, paper.version)] == [1, 3]
    assert not database.load_task(task.task_id).evidence

def test_legacy_pdf_evidence_is_clickable_and_keeps_one_note(source_task, local_store):
    import json
    import re
    from html import unescape
    from literature import annotations
    from streamlit.components.v2.bidi_component.main import _make_trigger_id

    source, task = source_task
    paper = pdf_parser.import_paper(Task("Temp", "Sample"), task.papers[0], source)
    task = database.save_task(replace(task, papers=[paper]))
    item = create_evidence(task, paper.paper_id, 1, "First page has its own result.")
    task = database.save_task(replace(task, evidence=[item]))
    database.save_evidence_note(task.task_id, item.evidence_id, "旧版已有备注", expected="")
    app = AppTest.from_file(ROOT / "app.py", default_timeout=15).run()
    app.button(key="workspace-nav:sources").click().run()
    next(b for b in app.button if b.label == "打开").click().run()
    marker = next(h.value for h in app.html if "data-rm-pdf-target=" in h.value)
    payload = json.loads(unescape(re.search(r'data-rm-pdf-target="([^"]+)"', marker)[1]))
    mark, = payload["underlines"]
    assert mark["marks"] and mark["id"] == f"evidence:{item.evidence_id}"
    component = next(e for e in app.get("bidi_component") if "rm-selection" in e.proto.id)
    states = app._tree.get_widget_states()
    event = states.widgets.add()
    event.id = _make_trigger_id(component.proto.id, "events")
    event.json_trigger_value = json.dumps([{"event": "annotation", "value": mark["id"]}])
    app._run(states)
    assert not app.exception and not app.error
    assert any(t.value == "旧版已有备注" for t in app.text)
    assert any(b.label == "移出证据库" for b in app.button)
    annotations.update_evidence_note(task.task_id, item.evidence_id, "新的同一份备注", expected="旧版已有备注")
    assert annotations.for_paper(task.task_id, paper.paper_id, paper.version)[0].note == "新的同一份备注"
    assert database.load_task(task.task_id).evidence == [item]
