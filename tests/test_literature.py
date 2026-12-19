from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock

import pymupdf
import pytest
import requests
from streamlit.testing.v1 import AppTest

from core import database
from core.config import ROOT
from core.models import Metadata, Paper, Task
from literature import crossref, openalex, pdf_parser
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
    app.sidebar.radio[0].set_value("文献与证据").run()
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
    page.sidebar.radio[0].set_value("文献与证据").run()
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
    assert any("已保存证据" == heading.value for heading in page.subheader)
    first_jump = next(button for button in page.button if button.label == "回到证据原页").key

    page.text_area[0].set_value("A ball\nfalls to the ground.")
    next(button for button in page.button if button.label == "保存证据").click().run()
    assert any(message.value == "这条证据已保存。" for message in page.info)
    assert sum(button.label == "回到证据原页" for button in page.button) == 1

    page.number_input[0].set_value(1).run()
    page.text_area[0].set_value("First page has its own result.")
    next(button for button in page.button if button.label == "保存证据").click().run()
    assert len([box for box in page.selectbox if box.label == "阅读论文"]) == 1
    assert sum(button.label == "回到证据原页" for button in page.button) == 2
    next(button for button in page.button if button.key == first_jump).click().run()
    assert not page.exception
    assert not page.error
    assert page.number_input[0].value == 3
    assert "A ball falls to the ground." in page.code[0].value
    assert page.get("image")
    page.segmented_control[0].set_value("文献库").run()
    page.segmented_control[0].set_value("证据阅读").run()
    assert page.number_input[0].value == 3


def test_literature_reads_saved_records_through_task_database(source_task, monkeypatch, local_store):
    source, task = source_task
    monkeypatch.setattr(pdf_parser, "DATA_DIR", source.parent / "data")
    paper = pdf_parser.import_paper(Task("T1", "Example task"), task.papers[0], source)
    database.save_task(replace(task, papers=[paper]))
    page = AppTest.from_file(ROOT / "app.py", default_timeout=10).run()
    page.sidebar.radio[0].set_value("文献与证据").run()
    next(button for button in page.button if button.label == "打开").click().run()

    assert not page.exception
    assert not page.error
    assert "First page has its own result." in page.code[0].value
    assert not any("本地联调" in item.value for item in page.caption)
