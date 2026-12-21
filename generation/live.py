"""官方服务地址，按本地配置选择百炼或同济 AGI。"""
import logging
import re
from time import perf_counter

import requests
from urllib.parse import urlsplit, urlunsplit

from core.config import load_settings
from core.models import GenerationResult
from generation.diagnostics import checked_json


TONGJI_ENDPOINT = "https://agi.tongji.edu.cn/v1/chat/completions"


def provider():
    return load_settings().get("LLM_PROVIDER", "qwen")


def key_name(service=None):
    return {"tongji": "TONGJI_API_KEY", "qwen": "QWEN_API_KEY", "custom": "CUSTOM_API_KEY"}.get(
        service or provider(), "QWEN_API_KEY")


def provider_label():
    return {"tongji": "同济大学 AGI", "qwen": "阿里云百炼", "custom": "自定义模型"}.get(provider(), "未配置模型")


def configuration(settings=None):
    settings = load_settings() if settings is None else settings
    service = settings.get("LLM_PROVIDER", "qwen")
    if service == "custom":
        model = settings.get("CUSTOM_MODEL", "").strip()
        if not re.fullmatch(r"[a-zA-Z0-9._:/-]{1,160}", model):
            raise ValueError("请输入有效的模型 ID。")
        try:
            url = urlsplit(settings.get("CUSTOM_API_URL", "").strip())
            _ = url.port
        except ValueError:
            raise ValueError("请检查 API 地址。") from None
        if (not url.hostname or url.username or url.password or url.query or url.fragment
                or not (url.scheme == "https" or
                        url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1"))):
            raise ValueError("请输入 HTTPS API 地址，本地模型可使用 localhost HTTP 地址。")
        path = url.path.rstrip("/")
        if not path.endswith("/chat/completions"):
            path += "/chat/completions"
        return model, urlunsplit((url.scheme, url.netloc, path, "", ""))
    if service == "tongji":
        model = settings.get("TONGJI_MODEL", "DeepSeek-V4.1-Flash")
        if not re.fullmatch(r"[a-zA-Z0-9._-]+", model):
            raise ValueError("请核对同济模型 ID。")
        return model, TONGJI_ENDPOINT
    if service != "qwen":
        raise ValueError("请选择模型服务商。")
    workspace = settings.get("QWEN_WORKSPACE_ID", "")
    if workspace and not re.fullmatch(r"[a-zA-Z0-9-]{1,63}", workspace):
        raise ValueError("请检查北京业务空间 ID，只填写 ID，不要粘贴网址。")
    host = f"{workspace}.cn-beijing.maas.aliyuncs.com" if workspace else "dashscope.aliyuncs.com"
    model = settings.get("QWEN_MODEL", "qwen-plus")
    if not re.fullmatch(r"qwen[a-zA-Z0-9._-]*", model):
        raise ValueError("请核对 Qwen 模型 ID。")
    return model, f"https://{host}/compatible-mode/v1/chat/completions"


def valid_api_key(key):
    return bool(key and key.isascii() and not any(c.isspace() for c in key))


def connection_body(model):
    return {"model": model, "messages": [{"role": "user", "content": "Reply OK."}],
            "max_tokens": 32, "stream": False}


def _post(endpoint, key, body, *, read_timeout):
    try:
        return requests.post(endpoint, headers={"Authorization": "Bearer " + key},
                             json=body, timeout=(8, read_timeout), allow_redirects=False)
    except requests.exceptions.SSLError:
        detail = "TLS 连接失败，请检查证书和服务地址。"
    except requests.exceptions.ProxyError:
        detail = "代理连接失败，请检查代理和网络设置。"
    except requests.Timeout:
        detail = "模型请求超时。"
    except requests.RequestException:
        detail = "连接失败，请检查 API 地址和网络。"
    # Do not chain the transport exception, which can contain credentials or URLs.
    raise RuntimeError(detail + "未知是否已计费。未自动重试，请先检查服务调用记录。")


def test_connection(settings):
    model, endpoint = configuration(settings)
    key = settings.get({"tongji": "TONGJI_API_KEY", "qwen": "QWEN_API_KEY",
                        "custom": "CUSTOM_API_KEY"}[settings.get("LLM_PROVIDER", "qwen")], "")
    if not valid_api_key(key):
        raise ValueError("请输入有效的 API Key。")
    body = connection_body(model)
    response = _post(endpoint, key, body, read_timeout=20)
    data = checked_json(response, operation="测试连接", key=key, prompt=body["messages"][0]["content"])
    try:
        message = data["choices"][0]["message"]
        if not isinstance(message, dict):
            raise ValueError
    except (ValueError, TypeError, IndexError, KeyError):
        raise RuntimeError("服务响应与 Chat Completions 接口不兼容。") from None


def payload(request, *, service=None):
    body = {"model": request.model, "messages": [{"role": "user", "content": request.prompt}],
            "response_format": {"type": "json_object"}, "enable_thinking": False, "stream": False}
    if request.max_tokens is not None:
        body["max_tokens"] = request.max_tokens
    host = urlsplit(request.endpoint).hostname or ""
    if not (host == "dashscope.aliyuncs.com" or host.endswith(".cn-beijing.maas.aliyuncs.com")) or (service or provider()) == "custom":
        body.pop("enable_thinking")
        body.pop("response_format")
        # 依赖现有 JSON 指令与后端解析校验。
    return body


def estimate(model, inputs, outputs):
    # 北京非思考模式公开标价，未抵扣缓存和免费额度。只估算小请求。
    if model != "qwen-plus" or not all(type(n) is int and n >= 0 for n in (inputs, outputs)):
        return None
    if not 0 < inputs <= 128000:
        return None
    return round((inputs * 0.8 + outputs * 2) / 1_000_000, 9)


def _response_error(request, code, detail):
    # Record only our fixed category, not the provider's raw response, prompt or key.
    logging.getLogger(__name__).warning(
        "Model response rejected: kind=%s code=%s", request.kind, code)
    suffix = "已保留原草稿。" if request.kind in ("summary", "synthesis") else ""
    return RuntimeError(detail + suffix)


def send(request):
    from generation import consent

    settings = load_settings()
    service = settings.get("LLM_PROVIDER", "qwen")
    if request.mode != "live" or (request.model, request.endpoint) != configuration(settings):
        raise PermissionError("模型或地址与当前配置不符，请重新预览。")
    key = settings.get(key_name(service), "")
    if not valid_api_key(key):
        raise ValueError("请在「模型设置」中填写有效的 API Key。")
    body = payload(request, service=service)
    consent.consume_for_send(request, body)
    start = perf_counter()
    response = _post(request.endpoint, key, body, read_timeout=60)
    elapsed = round((perf_counter() - start) * 1000)
    consent.record_outcome(request, "received" if response.status_code == 200 else "failed")
    data = checked_json(response, operation="模型请求", key=key, prompt=request.prompt,
                        local_id=request.request_id)
    try:
        choice = data["choices"][0]
        if not isinstance(choice, dict):
            raise ValueError
    except (KeyError, TypeError, ValueError, IndexError):
        raise _response_error(request, "invalid_response",
                              "模型返回格式不兼容，无法读取生成结果。") from None

    reason = choice.get("finish_reason")
    if reason == "length":
        limit = f"{request.max_tokens} token" if request.max_tokens is not None else "服务端"
        raise _response_error(request, "length", f"模型达到 {limit}输出上限，结果被截断。")
    if reason == "content_filter":
        raise _response_error(request, "filtered", "模型服务拦截了本次输出。")
    message = choice.get("message")
    if not isinstance(message, dict):
        raise _response_error(request, "invalid_message", "模型响应缺少有效的消息字段。")
    content = message.get("content")
    if content is None or isinstance(content, str) and not content.strip():
        reasoning = message.get("reasoning_content")
        if isinstance(reasoning, str) and reasoning.strip():
            raise _response_error(request, "reasoning_only", "模型只返回了推理过程，没给出可用正文。")
        raise _response_error(request, "empty_content", "模型没有返回正文。")
    if not isinstance(content, str):
        raise _response_error(request, "invalid_content", "模型返回的正文不是可读取的文本。")
    if reason != "stop":
        raise _response_error(request, "unexpected_finish", "模型没有按预期结束，未使用这次输出。")

    usage = data.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    inputs, outputs = usage.get("prompt_tokens"), usage.get("completion_tokens")
    return GenerationResult(request.request_id, content, elapsed, inputs, outputs,
                            estimate(request.model, inputs, outputs) if service == "qwen" else None)
