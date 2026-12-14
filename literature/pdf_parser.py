"""接口约定见 docs/README.md，业务逻辑待实现。"""

from pathlib import Path
from core.models import Metadata, Paper, Task


def extract_pages(path: Path) -> dict[int, str]:
    """按物理页码提取 PDF 文本，保留空白页，没有文本层时抛出 ValueError。"""
    raise NotImplementedError("literature.pdf_parser.extract_pages 尚未实现")


def import_paper(task: Task, metadata: Metadata, pdf: Path | None = None) -> Paper:
    """分配论文 ID，托管可选 PDF 并记录指纹，返回尚未保存的论文。"""
    raise NotImplementedError("literature.pdf_parser.import_paper 尚未实现")


def replace_paper(paper: Paper, metadata: Metadata, pdf: Path | None = None) -> Paper:
    """保留 ID 并递增来源版本，未提供新 PDF 时保留原文件。"""
    raise NotImplementedError("literature.pdf_parser.replace_paper 尚未实现")
