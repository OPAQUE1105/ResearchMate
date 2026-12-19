"""百炼北京地域。只允许官方域名，不从页面接收任意 URL。"""
import os
import re
from time import perf_counter

import requests
from dotenv import dotenv_values

from core.config import ROOT, load_settings
from core.models import GenerationResult


def configuration():
    settings = load_settings()
    workspace = (os.getenv("QWEN_WORKSPACE_ID", dotenv_values(
        ROOT / ".env", encoding="utf-8-sig", interpolate=False
    ).get("QWEN_WORKSPACE_ID")) or "").strip()
    if workspace and not re.fullmatch(r"[a-zA-Z0-9-]{1,63}", workspace):
        raise ValueError("请检查北京业务空间 ID，只填写 ID，不要粘贴网址。")
    host = f"{workspace}.cn-beijing.maas.aliyuncs.com" if workspace else "dashscope.aliyuncs.com"
    model = settings.get("QWEN_MODEL", "qwen-plus")
    if not re.fullmatch(r"qwen[a-zA-Z0-9._-]*", model):
        raise ValueError("请核对 QWEN_MODEL，例如 qwen-plus。")
    return model, f"https://{host}/compatible-mode/v1/chat/completions"


def payload(request):
    return {"model": request.model, "messages": [{"role": "user", "content": request.prompt}],
            "max_tokens": request.max_tokens, "response_format": {"type": "json_object"},
            "enable_thinking": False, "stream": False}


def estimate(model, inputs, outputs):
    # 北京非思考模式公开标价，未抵扣缓存和免费额度。只估算小请求。
    if model != "qwen-plus" or not all(type(n) is int and n >= 0 for n in (inputs, outputs)):
        return None
    if not 0 < inputs <= 128000:
        return None
    return round((inputs * 0.8 + outputs * 2) / 1_000_000, 9)


def send(request):
    from generation import consent

    if request.mode != "live" or (request.model, request.endpoint) != configuration():
        raise PermissionError("模型或地址与当前配置不符，请重新预览。")
    key = load_settings().get("QWEN_API_KEY", "")
    if not key or not key.isascii() or any(c.isspace() for c in key):
        raise ValueError("请先在本机 .env 中填写有效的 QWEN_API_KEY。")
    body = payload(request)
    consent.consume_consent(request)
    start = perf_counter()
    try:
        response = requests.post(request.endpoint, headers={"Authorization": "Bearer " + key},
                                 json=body, timeout=(8, 60), allow_redirects=False)
    except requests.RequestException:
        raise RuntimeError("连接失败或超时，未知是否已计费。未自动重试，请先检查百炼记录。") from None
    elapsed = round((perf_counter() - start) * 1000)
    if response.status_code != 200:
        reason = {401: "请核对密钥和地域", 403: "请检查模型权限及额度",
                  429: "请求受限，请检查配额", 400: "请检查模型名和参数"}.get(
                      response.status_code, "请检查百炼服务状态")
        raise RuntimeError(f"百炼返回 HTTP {response.status_code}，{reason}。未自动重试。")
    try:
        data = response.json()
        choice = data["choices"][0]
        content = choice["message"]["content"]
        if choice.get("finish_reason") != "stop" or not isinstance(content, str):
            raise ValueError
        usage = data.get("usage") or {}
        inputs, outputs = usage.get("prompt_tokens"), usage.get("completion_tokens")
        return GenerationResult(request.request_id, content, elapsed, inputs, outputs,
                                estimate(request.model, inputs, outputs))
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        raise RuntimeError("百炼响应不完整，已保留原草稿。") from None
