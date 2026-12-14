"""接口约定见 docs/README.md，业务逻辑待实现。"""

from core.models import Draft, GenerationRequest, GenerationResult, Task


def parse_synthesis(task: Task, request: GenerationRequest, result: GenerationResult) -> list[Draft]:
    """按观点解析跨篇综述，拒绝未知或未经选择的证据 ID。"""
    raise NotImplementedError("generation.synthesis.parse_synthesis 尚未实现")
