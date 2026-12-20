"""从 PDF 文本层读取物理页，并校验已登记的来源文件。"""

from dataclasses import fields, replace
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from uuid import uuid4

import pymupdf

from core.config import DATA_DIR, ROOT
from core.models import Metadata, Paper, Task
from literature.identifiers import normalize_doi


_TEXT_FLAGS = pymupdf.TEXTFLAGS_TEXT & ~pymupdf.TEXT_PRESERVE_LIGATURES
_DOI_LINE = re.compile(r"(?:\bdoi\s*:\s*|https?://(?:dx\.)?doi\.org/)(10\.\d{4,}(?:\.\d+)*/[^\s<>]+)", re.I)
_PUBLISHED_YEAR = re.compile(r"^\s*(?:published(?: online)?|publication date)\s*:\s*[^\n]{0,50}?\b((?:18|19|20)\d{2})\b", re.I | re.M)


def _open_pdf(source: Path | bytes) -> pymupdf.Document:
    try:
        if isinstance(source, bytes):
            document = pymupdf.open(stream=source, filetype="pdf")
        else:
            document = pymupdf.open(source)
    except (OSError, RuntimeError) as error:
        raise ValueError("无法打开 PDF，请检查文件是否存在或损坏。") from error

    if not document.is_pdf or document.needs_pass:
        document.close()
        raise ValueError("请提供可直接阅读的 PDF 文件。")
    return document


def extract_pages(path: Path) -> dict[int, str]:
    """按物理页码提取 PDF 文本，保留空白页，没有文本层时抛出 ValueError。"""
    with _open_pdf(path) as document:
        pages = {
            number: page_text(page)
            for number, page in enumerate(document, start=1)
        }
    if not any(text.strip() for text in pages.values()):
        raise ValueError("PDF 中没有可提取的文本，请提供带文本层的版本。")
    return pages


def page_text(page: pymupdf.Page) -> str:
    """以原始文本顺序读取页面，并将印刷连字展开为普通字符。"""
    return page.get_text(flags=_TEXT_FLAGS)


def _paper_path(paper: Paper) -> Path:
    if not paper.pdf_path or not paper.sha256:
        raise ValueError("此论文没有已登记的 PDF 文件和指纹。")

    root = ROOT.resolve()
    relative_path = Path(paper.pdf_path)
    path = (root / relative_path).resolve()
    if relative_path.anchor or not path.is_relative_to(root):
        raise ValueError("PDF 路径必须位于 ResearchMate 项目目录内。")
    return path


def _verified_bytes(path: Path, digest: str) -> bytes:
    try:
        content = path.read_bytes()
    except OSError as error:
        raise ValueError("无法读取已登记的 PDF 文件。") from error
    if sha256(content).hexdigest() != digest:
        raise ValueError("PDF 文件已变更，请重新确认来源版本。")
    return content


def open_paper_pdf(paper: Paper) -> pymupdf.Document:
    """从通过指纹校验的文件字节打开论文。调用方负责关闭文档。"""
    return _open_pdf(_verified_bytes(_paper_path(paper), paper.sha256))


def verify_paper_file(paper: Paper) -> None:
    """发送前重新核对磁盘内容，不依赖缓存或文件时间。"""
    _verified_bytes(_paper_path(paper), paper.sha256)


@lru_cache(maxsize=12)
def _text_pages(path: Path, digest: str, version: int, stamp: tuple[int, ...]) -> tuple[str, ...]:
    # 仅保留不可变的页文本，不跨线程共享 PyMuPDF 文档或保留原始 PDF。
    with _open_pdf(_verified_bytes(path, digest)) as document:
        return tuple(page_text(page) for page in document)


def paper_texts(paper: Paper) -> tuple[str, ...]:
    """模型请求及全文搜索复用同一来源版本的文本，文件变化或缺失立即失效。"""
    path = _paper_path(paper)
    try:
        stat = path.stat()
    except OSError as error:
        raise ValueError("无法读取已登记的 PDF 文件。") from error
    stamp = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    return _text_pages(path, paper.sha256, paper.version, stamp)


def read_paper_page(paper: Paper, page: int) -> str:
    """从通过指纹校验的文件字节读取指定物理页。"""
    with open_paper_pdf(paper) as document:
        if type(page) is not int or not 1 <= page <= len(document):
            raise ValueError("PDF 页码无效，页码从 1 开始。")
        return page_text(document[page - 1])


def suggest_pdf_metadata(content: bytes) -> Metadata:
    """从 PDF 属性和首页的明确标记提取待核对的书目信息。"""
    with _open_pdf(content) as document:
        properties = document.metadata or {}
        first_page = page_text(document[0]) if len(document) else ""
    title = " ".join((properties.get("title") or "").split())
    if title.casefold() in {"untitled", "microsoft word", "document", "unknown"}:
        title = ""
    author = " ".join((properties.get("author") or "").split())
    if author.casefold() in {"unknown", "anonymous"}:
        author = ""
    year = _PUBLISHED_YEAR.search(first_page)
    candidates = set()
    for raw in _DOI_LINE.findall(first_page):
        doi = normalize_doi(raw.rstrip(".,;"))
        if doi:
            candidates.add(doi)
    return Metadata(title, author, int(year[1]) if year else None, next(iter(candidates)) if len(candidates) == 1 else None)


def bibliographic_fields(metadata: Metadata) -> dict:
    return {field.name: getattr(metadata, field.name) for field in fields(Metadata)}


def _store_pdf(paper: Paper, content: bytes, digest: str, uploads_dir: Path | None) -> Paper:
    with _open_pdf(content) as document:
        if not any(page_text(page).strip() for page in document):
            raise ValueError("PDF 中没有可提取的文本，请提供带文本层的版本。")

    root = ROOT.resolve()
    directory = (uploads_dir if uploads_dir is not None else DATA_DIR / "uploads").resolve()
    if not directory.is_relative_to(root):
        raise ValueError("PDF 托管目录必须位于 ResearchMate 项目目录内。")
    path = directory / f"{uuid4().hex}-v{paper.version}.pdf"
    temporary = None
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=directory, suffix=".tmp", delete=False) as output:
            temporary = Path(output.name)
            output.write(content)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

    return replace(paper, pdf_path=path.relative_to(root).as_posix(), sha256=digest)


def import_pdf_bytes(
    task: Task, metadata: Metadata, content: bytes, *, uploads_dir: Path | None = None
) -> Paper:
    """将已验证的 PDF 字节写入本地托管目录，并返回尚未保存到任务的记录。"""
    digest = sha256(content).hexdigest()
    if any(paper.sha256 == digest for paper in task.papers):
        raise ValueError("这份 PDF 已在当前任务中，可以在阅读区直接打开。")
    paper = Paper(**bibliographic_fields(metadata), paper_id=uuid4().hex)
    return _store_pdf(paper, content, digest, uploads_dir)


def _read_upload(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as error:
        raise ValueError("无法读取待导入的 PDF 文件。") from error


def import_paper(task: Task, metadata: Metadata, pdf: Path | None = None) -> Paper:
    """分配论文 ID，托管可选 PDF 并记录指纹，返回尚未保存的论文。"""
    if pdf is None:
        return Paper(**bibliographic_fields(metadata), paper_id=uuid4().hex)
    return import_pdf_bytes(task, metadata, _read_upload(pdf))


def replace_paper_bytes(
    paper: Paper, metadata: Metadata, content: bytes | None, *, uploads_dir: Path | None = None
) -> Paper:
    """准备新版来源，新 PDF 使用独立文件，保留已有证据的旧版本记录。"""
    updated = replace(paper, **bibliographic_fields(metadata), version=paper.version + 1)
    if content is None:
        return updated
    return _store_pdf(updated, content, sha256(content).hexdigest(), uploads_dir)


def replace_paper(paper: Paper, metadata: Metadata, pdf: Path | None = None) -> Paper:
    """保留 ID 并递增来源版本，未提供新 PDF 时保留原文件。"""
    return replace_paper_bytes(paper, metadata, _read_upload(pdf) if pdf is not None else None)
