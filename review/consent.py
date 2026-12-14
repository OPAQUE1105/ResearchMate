"""接口约定见 docs/README.md，业务逻辑待实现。"""

from core.models import Consent, GenerationRequest


def preview_request(request: GenerationRequest) -> Consent:
    """保存待授权记录，预览显示完整请求，不发起外部调用。"""
    raise NotImplementedError("review.consent.preview_request 尚未实现")


def decide_consent(request: GenerationRequest, *, allow: bool) -> Consent:
    """按用户决定保存允许或拒绝的结果，须匹配预览。"""
    raise NotImplementedError("review.consent.decide_consent 尚未实现")


def revoke_consent(task_id: str, request_id: str) -> Consent:
    """撤销尚未发送的授权。"""
    raise NotImplementedError("review.consent.revoke_consent 尚未实现")


def consume_consent(request: GenerationRequest) -> Consent:
    """核对最新来源、请求指纹与许可，原子消费并提交，失败抛出 PermissionError。"""
    raise NotImplementedError("review.consent.consume_consent 尚未实现")
