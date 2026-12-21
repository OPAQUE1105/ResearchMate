"""文献库中的检索、导入和来源维护。"""

from dataclasses import replace
from hashlib import sha256
from html import escape
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import streamlit as st

from core import database
from core.models import Metadata, Paper, Task
from literature import crossref, open_pdf, openalex, pdf_parser
from literature.identifiers import normalize_doi


_DEMO_PAPERS = Path("samples/papers/video-physics/video-physics-evidence.json")


def save_task(task: Task, preview: bool) -> Task:
    if preview:
        st.session_state[f"literature:task:{task.task_id}"] = task
        return task
    return database.save_task(task)


def _session_uploads(task_id: str) -> Path:
    key = f"literature:uploads:{task_id}"
    if key not in st.session_state:
        parent = pdf_parser.DATA_DIR / "uploads"
        parent.mkdir(parents=True, exist_ok=True)
        st.session_state[key] = TemporaryDirectory(dir=parent, prefix="preview-")
    return Path(st.session_state[key].name)


def _matching_paper(papers: list[Paper], metadata: Metadata, *, except_id: str = "") -> Paper | None:
    doi = normalize_doi(metadata.doi)
    for paper in papers:
        if paper.paper_id == except_id:
            continue
        saved_doi = normalize_doi(paper.doi)
        if doi and saved_doi:
            if saved_doi == doi:
                return paper
        elif metadata.url and paper.url == metadata.url:
            return paper
    return None


def _record_summary(metadata: Metadata, *, status: str = "") -> None:
    facts = [part for part in (status, str(metadata.year) if metadata.year else "", metadata.author) if part]
    st.html(f"""
        <div class="rm-paper-record">
          <h3>{escape(metadata.title or '题名未提供')}</h3>
          <p>{escape(' · '.join(facts))}</p>
        </div>
        """)


def _get_pdf(task: Task, key: str, preview: bool, record: openalex.SearchResult, previous: Paper | None) -> None:
    status = st.empty()

    def progress(size: int, total: int) -> None:
        received = f"已下载 {size / 1048576:.1f} MB"
        if total > 0:
            status.progress(min(size / total, 1.0), text=f"{received} / {total / 1048576:.1f} MB")
        else:
            status.caption(received)

    try:
        with st.spinner("正在获取并检查开放 PDF…"):
            content = open_pdf.download_open_pdf(record.pdf_urls, progress=progress)
            status.caption("正在检查 PDF 文本和文件指纹…")
            directory = _session_uploads(task.task_id) if preview else None
            if previous:
                digest = sha256(content).hexdigest()
                if any(item.sha256 == digest for item in task.papers):
                    raise ValueError("这份 PDF 已在当前任务中。")
                paper = pdf_parser.replace_paper_bytes(previous, previous, content, uploads_dir=directory)
            else:
                paper = pdf_parser.import_pdf_bytes(task, record, content, uploads_dir=directory)
    except (RuntimeError, ValueError, OSError) as error:
        fallback = "可在「任务文献」中附加本地 PDF。" if previous else "可先加入文献库，再附加本地 PDF。"
        st.error(f"{error} {fallback}")
        return
    finally:
        status.empty()
    if _save_paper(task, paper, key, preview, previous):
        st.session_state[f"{key}:notice"] = ("success", f"已获取《{paper.title}》的 PDF，可在任务文献中打开。")
        st.rerun()


def _result_label(index: int, record: Metadata) -> str:
    badge = "开放 PDF · " if isinstance(record, openalex.SearchResult) and record.pdf_urls else ""
    return f"{index + 1}. {badge}{record.title}"


def _search_panel(task: Task, key: str, preview: bool) -> None:
    results_key = f"{key}:search-results"
    with st.container(border=True, key="rm-search"):
        st.subheader("检索论文")
        with st.form(f"{key}:search", border=False):
            query = st.text_input("OpenAlex 关键词", placeholder="论文题名或主题，例如 PhyWorldBench")
            searched = st.form_submit_button("搜索 OpenAlex", type="primary")
        if searched:
            st.session_state.pop(results_key, None)
            st.session_state.pop(f"{key}:result", None)
            try:
                with st.spinner("正在检索论文…"):
                    st.session_state[results_key] = openalex.search_papers(query)
            except (ValueError, RuntimeError) as error:
                st.error(str(error))

        results = st.session_state.get(results_key)
        if results is None:
            return
        if not results:
            st.info("没有符合条件的论文。可以调整关键词或导入本地 PDF。")
            return
        selected = st.selectbox(
            "检索结果", list(range(len(results))),
            format_func=lambda index: _result_label(index, results[index]),
            key=f"{key}:result",
        )
        record = results[selected]
        _record_summary(record, status=f"DOI {record.doi}" if record.doi else "")
        if isinstance(record, openalex.SearchResult) and record.abstract:
            st.html(f'<div class="rm-abstract"><strong>摘要</strong><p>{escape(record.abstract)}</p></div>')
        else:
            st.caption("OpenAlex 暂未提供这篇论文的摘要。")

        previous = _matching_paper(task.papers, record)
        if previous and previous.pdf_path:
            st.caption("已在文献库中，可直接打开 PDF。")
            return
        if previous:
            st.caption("已在文献库中，尚未附加 PDF。")
        available = isinstance(record, openalex.SearchResult) and bool(record.pdf_urls)
        if not available:
            st.caption("未找到可直接下载的开放 PDF，可在文献库中附加本地文件。")
        elif previous and any(e.paper_id == previous.paper_id and e.paper_version == previous.version
                              for e in task.evidence):
            st.warning("附加 PDF 后来源版本会更新，之前保存的证据需要重新摘录。")
        with st.container(horizontal=True):
            label = "一键获取 PDF" if previous else "获取 PDF 并加入文献库"
            fetch = available and st.button(label, key=f"{key}:get-pdf:{selected}", type="primary")
            add = not previous and st.button("仅保存书目" if available else "加入文献库", key=f"{key}:add-result")
        if fetch:
            _get_pdf(task, key, preview, record, previous)
        elif add:
            paper = pdf_parser.import_paper(task, record)
            if _save_paper(task, paper, key, preview):
                st.session_state[f"{key}:manage"] = paper.paper_id
                st.rerun()


def _save_paper(task: Task, paper: Paper, key: str, preview: bool, previous: Paper | None = None) -> bool:
    papers = ([paper if item.paper_id == previous.paper_id else item for item in task.papers]
              if previous else [*task.papers, paper])
    try:
        save_task(replace(task, papers=papers), preview)
    except (KeyError, ValueError, RuntimeError) as error:
        if paper.pdf_path and (previous is None or paper.pdf_path != previous.pdf_path):
            (pdf_parser.ROOT / paper.pdf_path).unlink(missing_ok=True)
        st.error(f"无法保存论文：{error}")
        return False
    message = f"已更新 {paper.title} 至 v{paper.version}" if previous else f"已加入 {paper.title}"
    st.session_state[f"{key}:notice"] = ("success", message)
    return True


def _apply_crossref(key: str, record: Metadata) -> None:
    for field, value in (("title", record.title), ("author", record.author),
                         ("year", record.year), ("doi", record.doi)):
        if value:
            st.session_state[f"{key}:{field}"] = str(value)
    st.session_state[f"{key}:adopted"] = record
    st.session_state.pop(f"{key}:crossref", None)


def _book_form(key: str, base: Metadata, save_label: str) -> Metadata | None:
    defaults = ("title", base.title), ("author", base.author), ("year", str(base.year) if base.year else ""), ("doi", base.doi or "")
    for field, value in defaults:
        st.session_state.setdefault(f"{key}:{field}", value)
    pending = st.session_state.get(f"{key}:crossref")
    entered_doi = st.session_state[f"{key}:doi"]
    if pending and normalize_doi(entered_doi) == pending.doi:
        with st.container(border=True):
            st.caption("Crossref 返回的书目信息")
            _record_summary(pending)
            st.button("采用 Crossref 书目", on_click=_apply_crossref, args=(key, pending), key=f"{key}:apply")

    with st.form(f"{key}:book", border=False):
        title = st.text_input("题名", value=None, key=f"{key}:title")
        author = st.text_input("作者", value=None, key=f"{key}:author", placeholder="多位作者用分号分隔")
        left, right = st.columns([2, 3])
        raw_year = left.text_input("年份", value=None, key=f"{key}:year")
        raw_doi = right.text_input("DOI", value=None, key=f"{key}:doi", placeholder="有 DOI 时填写")
        lookup = st.form_submit_button("核对 DOI")
        save = st.form_submit_button(save_label, type="primary", width="stretch")

    if lookup:
        st.session_state.pop(f"{key}:crossref", None)
        try:
            with st.spinner("正在向 Crossref 核对 DOI…"):
                record = crossref.lookup_doi(raw_doi)
        except (ValueError, RuntimeError) as error:
            st.error(str(error))
        else:
            if record is None:
                st.info("Crossref 没有收录这条 DOI。可以核对原论文后手动填写。")
            else:
                st.session_state[f"{key}:crossref"] = record
                st.rerun()
        return None
    if not save:
        return None

    try:
        year = int(raw_year.strip()) if raw_year.strip() else None
        if year is not None and not 1 <= year <= 9999:
            raise ValueError
    except ValueError:
        st.error("请填写有效年份，或者留空。")
        return None
    doi = normalize_doi(raw_doi)
    if raw_doi.strip() and doi is None:
        st.error("请填写有效 DOI 或 doi.org 链接，也可以留空。")
        return None

    adopted = st.session_state.get(f"{key}:adopted")
    if adopted and adopted.doi == doi:
        base = replace(
            base, venue=adopted.venue or base.venue, url=adopted.url or base.url,
            volume=adopted.volume or base.volume, issue=adopted.issue or base.issue,
            pages=adopted.pages or base.pages,
        )
    elif doi != normalize_doi(base.doi) and normalize_doi(base.url):
        base = replace(base, url=f"https://doi.org/{doi}" if doi else None)
    return replace(base, title=title.strip() or base.title, author=author.strip(), year=year, doi=doi)


def _pdf_hints(key: str, upload) -> Metadata:
    cache_key = f"{key}:pdf-hints"
    cached = st.session_state.get(cache_key)
    if not cached or cached[0] != upload.file_id:
        try:
            hints = pdf_parser.suggest_pdf_metadata(upload.getvalue())
        except ValueError:
            hints = Metadata("", "")
        cached = (upload.file_id, hints)
        st.session_state[cache_key] = cached
    return cached[1]


def _import_panel(task: Task, key: str, preview: bool) -> None:
    with st.container(border=True, key="rm-import"):
        st.subheader("导入论文")
        upload_key = f"{key}:upload:{st.session_state.get(f'{key}:upload-count', 0)}"
        upload = st.file_uploader("上传本地 PDF", type=["pdf"], key=upload_key)
        if upload is None:
            return
        hints = _pdf_hints(key, upload)
        if hints.title or hints.author or hints.year or hints.doi:
            st.caption("书目已从 PDF 预填。请核对内容，缺失字段可以稍后补充。")
        else:
            st.caption("可以先导入阅读，书目信息可稍后补充。")
        base = replace(hints, title=hints.title or Path(upload.name).stem)
        metadata = _book_form(f"{key}:new:{upload.file_id}", base, "导入 PDF")
        if metadata is None:
            return
        if _matching_paper(task.papers, metadata):
            st.error("这篇论文已在文献库。请打开对应条目的「管理」附加 PDF。")
            return
        try:
            directory = _session_uploads(task.task_id) if preview else None
            paper = pdf_parser.import_pdf_bytes(task, metadata, upload.getvalue(), uploads_dir=directory)
        except (ValueError, OSError) as error:
            st.error(str(error))
            return
        if _save_paper(task, paper, key, preview):
            count_key = f"{key}:upload-count"
            st.session_state[count_key] = st.session_state.get(count_key, 0) + 1
            st.rerun()


def _manage_panel(task: Task, key: str, preview: bool, paper: Paper) -> None:
    with st.container(border=True, key="rm-import"):
        st.subheader("管理文献")
        st.button("导入新论文", on_click=st.session_state.pop, args=(f"{key}:manage", None))
        st.caption(f"当前来源 v{paper.version} · {'已附 PDF' if paper.pdf_path else '待附 PDF'}")
        editor_key = f"{key}:edit:{paper.paper_id}:{paper.version}"
        upload = st.file_uploader("替换本地 PDF" if paper.pdf_path else "附加本地 PDF", type=["pdf"], key=f"{editor_key}:pdf")
        affected = sum(item.paper_id == paper.paper_id and item.paper_version == paper.version for item in task.evidence)
        if affected:
            st.warning(f"保存来源变更后，当前版本的 {affected} 条证据需要重新摘录。")
        base = Metadata(**pdf_parser.bibliographic_fields(paper))
        metadata = _book_form(editor_key, base, "保存文献")
        if metadata is None:
            return
        if _matching_paper(task.papers, metadata, except_id=paper.paper_id):
            st.error("另一个文献条目已经使用这条 DOI 或来源链接。")
            return
        content = upload.getvalue() if upload is not None else None
        if content is None and metadata == base:
            st.info("书目和 PDF 没有变更。")
            return
        if content is not None:
            digest = sha256(content).hexdigest()
            if any(item.paper_id != paper.paper_id and item.sha256 == digest for item in task.papers):
                st.error("这份 PDF 已在另一篇任务文献中。")
                return
        try:
            directory = _session_uploads(task.task_id) if preview and content is not None else None
            updated = pdf_parser.replace_paper_bytes(paper, metadata, content, uploads_dir=directory)
        except (ValueError, OSError) as error:
            st.error(str(error))
            return
        if _save_paper(task, updated, key, preview, previous=paper):
            st.rerun()


def _open_reader(key: str, paper_id: str, reader_view: str) -> None:
    st.session_state[f"{key}:paper"] = paper_id
    st.session_state[f"{key}:view"] = reader_view


def _manage(key: str, paper_id: str) -> None:
    st.session_state[f"{key}:manage"] = paper_id


def _load_demo_papers(task: Task, key: str) -> None:
    try:
        sample = json.loads((pdf_parser.ROOT / _DEMO_PAPERS).read_text(encoding="utf-8"))
        papers = [Paper(**record) for record in sample["papers"]]
        for paper in papers:
            with pdf_parser.open_paper_pdf(paper):
                pass
    except (OSError, ValueError, KeyError, TypeError) as error:
        st.session_state[f"{key}:notice"] = ("error", f"无法载入演示论文：{error}")
        return
    copies = [replace(paper, paper_id=uuid4().hex) for paper in papers]
    save_task(replace(task, name=sample["name"], papers=copies), preview=True)


def render_library(task: Task, key: str, preview: bool, reader_view: str) -> None:
    library_column, import_column = st.columns([1.7, 1], gap="medium")
    with library_column:
        _search_panel(task, key, preview)
        with st.container(border=True, key="rm-library-list"):
            st.subheader("任务文献")
            if not task.papers:
                st.html("""
                    <div class="rm-empty">
                      <span class="rm-file-symbol" aria-hidden="true"></span>
                      <strong>文献库待添加论文</strong>
                      <span>搜索后加入文献库，或导入本地 PDF。</span>
                    </div>
                    """)
                if preview and (pdf_parser.ROOT / _DEMO_PAPERS).is_file():
                    st.button("载入三篇演示论文", on_click=_load_demo_papers, args=(task, key))

            for paper in task.papers:
                with st.container(border=True):
                    info_column, action_column = st.columns([4, 1.25], vertical_alignment="center")
                    with info_column:
                        status = f"PDF · v{paper.version}" if paper.pdf_path else "待附 PDF"
                        if not paper.author or paper.year is None:
                            status += " · 书目待补"
                        _record_summary(paper, status=status)
                    with action_column:
                        if paper.pdf_path:
                            st.button("打开", key=f"{key}:read:{paper.paper_id}",
                                      on_click=_open_reader, args=(key, paper.paper_id, reader_view), width="stretch")
                        st.button("管理" if paper.pdf_path else "附加 PDF", key=f"{key}:manage:{paper.paper_id}",
                                  on_click=_manage, args=(key, paper.paper_id), width="stretch")

    with import_column:
        selected = st.session_state.get(f"{key}:manage")
        paper = next((item for item in task.papers if item.paper_id == selected), None)
        if paper:
            _manage_panel(task, key, preview, paper)
        else:
            _import_panel(task, key, preview)
