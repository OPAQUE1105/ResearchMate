"""接口约定见 docs/README.md，业务逻辑待实现。"""

from core.models import GenerationRequest, Kind, Task


def build_request(task: Task, kind: Kind, evidence_ids: tuple[str, ...], *, model: str, endpoint: str, max_tokens: int = 2048) -> GenerationRequest:
    """生成新请求 ID 与完整预览，仅使用本任务所选证据。"""
    raise NotImplementedError("generation.prompts.build_request 尚未实现")
