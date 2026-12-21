"""Extract support information without passing provider text to the UI or logs."""
from collections.abc import Mapping
import logging
import re


# Providers can echo credentials, excerpts or instructions even in error fields.
# Only known protocol values and constrained request identifiers may leave here.
_CODES = {
    "auth": ("invalid_api_key", "invalidapikey", "invalid_token", "authentication_error",
             "token_expired", "unauthorized"),
    "model": ("model_access", "model_access_denied", "model_not_allowed", "model_permission_denied",
              "token_model_not_allowed"),
    "network": ("ip_not_allowed", "ip_forbidden", "ip_access_denied"),
    "missing": ("model_not_found", "modelnotfound"),
    "quota": ("insufficient_quota", "insufficient_user_quota", "quota_exceeded",
              "insufficient_balance", "arrearage"),
    "rate": ("rate_limit_exceeded", "rate_limit_error", "throttling"),
    "policy": ("content_policy_violation", "content_filter", "datainspectionfailed",
               "content_filter_error", "policy_violation", "policy_reject", "policy_rejected"),
    "size": ("context_length_exceeded", "input_too_long", "request_too_large"),
    "parameter": ("invalid_parameter", "invalidparameter", "unsupported_parameter"),
    "access": ("permission_denied", "permission_error", "access_denied", "forbidden"),
    "generic": ("invalid_request_error", "server_error", "openai_error", "new_api_error",
                "one_api_error", "api_error", "bad_request"),
}
_CATEGORY = {code: group for group, codes in _CODES.items() for code in codes}
_HINTS = {
    "auth": "服务端提示认证失败，请核对该服务的密钥和有效期。",
    "model": "服务端提示模型访问受限，请核对当前密钥可用的模型。",
    "network": "服务端提示来源 IP 受限，请核对平台的网络访问范围。",
    "missing": "服务端未找到可用模型，请核对模型 ID 和访问权限。",
    "quota": "服务端提示额度或余额不足，请核对套餐和密钥限额。",
    "rate": "服务端提示请求频率受限，请查看速率限制。",
    "policy": "服务端提示内容或安全策略限制，请核对平台使用规则。",
    "size": "服务端提示请求过长，请检查输入长度和输出上限。",
    "parameter": "服务端提示参数不受支持或无效，请核对模型参数。",
    "access": "服务端拒绝访问，具体限制未确认。请核对授权及访问策略。",
}

# Some compatible endpoints only supply a message. Never print that message.
_SIGNALS = {
    "policy": ("content policy violation", "content filter", "内容安全审核未通过", "违反安全策略", "内容被拦截"),
    "model": ("no access to model", "not allowed to access model", "无权访问模型", "无权使用该模型", "无权访问该模型"),
    "network": ("ip not allowed", "ip 不在白名单", "ip 不允许访问"),
    "auth": ("invalid api key", "incorrect api key", "无效的令牌", "令牌已过期"),
    "quota": ("insufficient quota", "insufficient balance", "额度不足", "余额不足", "额度已用尽"),
    "rate": ("rate limit exceeded", "请求过于频繁"),
    "size": ("maximum context length", "上下文长度超限"),
}


def _known(value):
    if isinstance(value, str) and value.isascii() and value.lower() in _CATEGORY:
        return value
    return ""


def _request_id(headers, data, error, key, prompt):
    candidates = [headers.get(name) for name in
                  ("x-request-id", "request-id", "x-dashscope-request-id", "x-oneapi-request-id",
                   "x-new-api-request-id", "x-trace-id")]
    for row in (data, error):
        candidates.extend(row.get(name) for name in ("request_id", "requestId", "trace_id"))
    for value in candidates:
        if not isinstance(value, str) or not 4 <= len(value) <= 96:
            continue
        if (key.lower() in value.lower() or value in prompt or "sk-" in value.lower()
                or not re.fullmatch(r"(?:req(?:uest)?[-_]|trace[-_]|rid[-_]|[0-9a-f]{8}|\d{6})[a-z0-9_-]+",
                                    value, re.ASCII | re.IGNORECASE)):
            continue
        return value
    return ""


def _hint(status, category, response_type):
    if category in _HINTS:
        return _HINTS[category]
    if 300 <= status < 400:
        return "服务返回重定向，已停止转发。请核对 API 地址。"
    if response_type == "HTML":
        return "收到网页响应，原因未确认。请核对 API 地址、网关和代理设置。"
    return {
        400: "请核对模型名和请求参数。",
        401: "请核对认证密钥和服务地址。",
        403: "访问被拒绝，原因未确认。请核对平台调用记录和访问策略。",
        404: "请核对 API 路径和模型 ID。",
        413: "请求过大，请减少输入内容。",
        429: "请求受限，请核对速率和配额。",
    }.get(status, "原因未确认，请核对服务状态和调用记录。")


def _parse(response, mime):
    raw = getattr(response, "content", None)
    content = raw if isinstance(raw, bytes) else b""
    if mime == "text/html" or content[:256].lstrip().lower().startswith((b"<!doctype html", b"<html")):
        return None, "HTML"
    if response.status_code != 200 and len(content) > 65536:
        return None, "响应过大"
    try:
        return response.json(), "JSON"
    except (ValueError, TypeError, RecursionError):
        if not content:
            return None, "空响应"
        return None, "无效 JSON" if "json" in mime else "文本"


def _category(code, kind, message):
    for label in (code, kind):
        if label and _CATEGORY[label] not in ("generic", "access"):
            return _CATEGORY[label]
    if isinstance(message, str):
        text = message[:1024].lower()
        matches = [name for name, signals in _SIGNALS.items() if any(s in text for s in signals)]
        if len(matches) == 1:
            return matches[0]
    return "access" if any(_CATEGORY.get(v) == "access" for v in (code, kind)) else "unknown"


def checked_json(response, *, operation, key, prompt, local_id=""):
    """Return the normal payload or raise a safe, actionable error for either client."""
    status = response.status_code
    raw = getattr(response, "headers", None)
    headers = {k.lower(): v for k, v in raw.items()} if isinstance(raw, Mapping) else {}
    mime = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    result, response_type = _parse(response, mime)
    data = result if isinstance(result, dict) else {}
    error = data.get("error")
    provider_error = error or ("choices" not in data and data.get("code") and data.get("message"))
    if status == 200 and response_type != "HTML" and not provider_error:
        return result

    detail = error if isinstance(error, dict) else data
    code = _known(detail.get("code")) or _known(data.get("code"))
    kind = _known(detail.get("type")) or _known(data.get("type"))
    message = error if isinstance(error, str) else detail.get("message", data.get("detail"))
    category = _category(code.lower(), kind.lower(), message)
    request_id = _request_id(headers, data, detail, key, prompt)
    # Match the id shown in the task's consent history even without a provider id.
    local = local_id[:8] if re.fullmatch("[0-9a-f]{32}", local_id) else ""
    logging.getLogger(__name__).warning(
        "Model request failed operation=%s http=%s response=%s category=%s code=%s type=%s "
        "request_id=%s local_id=%s", operation, status, response_type, category,
        code or "-", kind or "-", request_id or "-", local or "-")
    fields = [f"HTTP {status}", response_type]
    if code:
        fields.append(f"错误码 {code}")
    if kind and kind != code:
        fields.append(f"错误类型 {kind}")
    if request_id:
        fields.append(f"服务端请求 ID {request_id}")
    if local:
        fields.append(f"本地请求 {local}")
    raise RuntimeError(f"{operation}失败（{'，'.join(fields)}）。"
                       f"{_hint(status, category, response_type)}未自动重试。")
