"""兼容 C 模块原调用路径，统一使用 D 的正式授权接口。"""

from review.consent import (
    consume_consent, consume_for_send, decide_consent, preview_request, record_outcome, revoke_consent,
)
