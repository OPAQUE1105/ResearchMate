"""接口约定见 docs/README.md，业务逻辑待实现。"""

from core.models import GenerationRequest, GenerationResult


def generate(request: GenerationRequest) -> GenerationResult:
    """模拟模式只返回本地样例。真实请求发送前调用 D 的 consume_consent，失败不重发。"""
    raise NotImplementedError("generation.qwen_client.generate 尚未实现")
