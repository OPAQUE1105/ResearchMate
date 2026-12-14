"""接口约定见 docs/README.md，业务逻辑待实现。"""

from core.models import Metadata


def search_papers(query: str, *, limit: int = 10) -> list[Metadata]:
    """检索候选文献，不上传论文内容。"""
    raise NotImplementedError("literature.openalex.search_papers 尚未实现")
