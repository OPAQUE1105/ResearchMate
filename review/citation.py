"""接口约定见 docs/README.md，业务逻辑待实现。"""

from core.models import Paper


def format_citation(paper: Paper, *, suffix: str = "") -> str:
    """输出 APA 7 文内引用，suffix 用于同作者同年消歧。"""
    raise NotImplementedError("review.citation.format_citation 尚未实现")


def format_reference(paper: Paper, *, suffix: str = "") -> str:
    """生成参考文献条目，缺失信息不得编造。"""
    raise NotImplementedError("review.citation.format_reference 尚未实现")
