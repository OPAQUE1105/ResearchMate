"""官方服务地址，按本地配置选择百炼或同济 AGI。"""
import re
from time import perf_counter

import requests
from urllib.parse import urlsplit, urlunsplit

from core.config import load_settings
from core.models import GenerationResult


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


def test_connection(settings):
    model, endpoint = configuration(settings)
    key = settings.get({"tongji": "TONGJI_API_KEY", "qwen": "QWEN_API_KEY",
                        "custom": "CUSTOM_API_KEY"}[settings.get("LLM_PROVIDER", "qwen")], "")
    if not valid_api_key(key):
        raise ValueError("请输入有效的 API Key。")
    try:
        response = requests.post(endpoint, headers={"Authorization": "Bearer " + key},
                                 json=connection_body(model),
                                 timeout=(8, 20), allow_redirects=False)
    except requests.RequestException:
        raise RuntimeError("连接超时或失败，请检查 API 地址和网络。") from None
    if response.status_code != 200:
        raise RuntimeError(f"连接失败（HTTP {response.status_code}），请检查密钥、模型 ID 和额度。")
    try:
        message = response.json()["choices"][0]["message"]
        if not isinstance(message, dict):
            raise ValueError
    except (ValueError, TypeError, IndexError, KeyError):
        raise RuntimeError("服务响应与 Chat Completions 接口不兼容。") from None


def payload(request, *, service=None):
    body = {"model": request.model, "messages": [{"role": "user", "content": request.prompt}],
            "max_tokens": request.max_tokens, "response_format": {"type": "json_object"},
            "enable_thinking": False, "stream": False}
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
    try:
        response = requests.post(request.endpoint, headers={"Authorization": "Bearer " + key},
                                 json=body, timeout=(8, 60), allow_redirects=False)
    except requests.RequestException:
        raise RuntimeError("连接失败或超时，未知是否已计费。未自动重试，请先检查服务调用记录。") from None
    elapsed = round((perf_counter() - start) * 1000)
    consent.record_outcome(request, "received" if response.status_code == 200 else "failed")
    if response.status_code != 200:
        reason = {401: "请核对密钥和地域", 403: "请检查模型权限及额度",
                  429: "请求受限，请检查配额", 400: "请检查模型名和参数"}.get(
                      response.status_code, "请检查模型服务状态")
        raise RuntimeError(f"AI 服务返回 HTTP {response.status_code}，{reason}。未自动重试。")
    try:
        data = response.json()
        choice = data["choices"][0]
        content = choice["message"]["content"]
        if choice.get("finish_reason") != "stop" or not isinstance(content, str):
            raise ValueError
        usage = data.get("usage") or {}
        inputs, outputs = usage.get("prompt_tokens"), usage.get("completion_tokens")
        return GenerationResult(request.request_id, content, elapsed, inputs, outputs,
                                estimate(request.model, inputs, outputs) if service == "qwen" else None)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        raise RuntimeError("模型响应不完整，已保留原草稿。") from None
