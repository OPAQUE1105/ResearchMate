"""接口约定见 docs/README.md，业务逻辑待实现。"""

from core.models import Metadata


def lookup_doi(doi: str) -> Metadata | None:
    """用 DOI 核对元数据，未找到返回 None。"""
    raise NotImplementedError("literature.crossref.lookup_doi 尚未实现")
