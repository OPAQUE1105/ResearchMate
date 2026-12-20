"""Local model preferences, separate from task snapshots and exports."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from core import config

_FIELDS = {
    "LLM_PROVIDER", "QWEN_API_KEY", "QWEN_MODEL", "QWEN_WORKSPACE_ID",
    "TONGJI_API_KEY", "TONGJI_MODEL", "CUSTOM_API_KEY", "CUSTOM_MODEL", "CUSTOM_API_URL",
}


def path() -> Path:
    return config.DATA_DIR / "model-settings.json"


def read() -> dict[str, str]:
    try:
        raw = json.loads(path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (ValueError, OSError):
        raise ValueError("本地模型设置无法读取。") from None
    # 旧版 JSON 仍可直接读取，下次保存时统一迁移。
    if isinstance(raw, dict) and "dpapi_v1" in raw:
        if os.name != "nt":
            raise ValueError("此模型设置受 Windows 账户保护，请在原电脑上打开。")
        from core.windows_settings import unprotect
        raw = json.loads(unprotect(raw["dpapi_v1"]))
    if not isinstance(raw, dict):
        raise ValueError("本地模型设置格式错误。")
    return {k: v for k, v in raw.items() if k in _FIELDS and isinstance(v, str)}


def save(values: dict[str, str]) -> None:
    destination = path()
    destination.parent.mkdir(parents=True, exist_ok=True)
    filtered = {k: v for k, v in values.items() if k in _FIELDS and isinstance(v, str)}
    data = json.dumps(filtered, ensure_ascii=False).encode("utf-8")
    if os.name == "nt":
        from core.windows_settings import protect, restrict_access
        data = json.dumps({"dpapi_v1": protect(data)}).encode("ascii")
    temporary = None
    try:
        with NamedTemporaryFile(dir=destination.parent, delete=False) as handle:
            temporary = Path(handle.name)
            if os.name != "nt":
                os.chmod(temporary, 0o600)
            handle.write(data)
        if os.name == "nt":
            restrict_access(temporary)
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
