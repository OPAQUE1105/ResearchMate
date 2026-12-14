"""接口约定见 docs/README.md，业务逻辑待实现。"""

from core.models import Draft, GenerationRequest, GenerationResult, Task


def parse_summary(task: Task, request: GenerationRequest, result: GenerationResult) -> Draft:
    """验证请求和单篇证据，生成一条待审核摘要。"""
    raise NotImplementedError("generation.summary.parse_summary 尚未实现")
