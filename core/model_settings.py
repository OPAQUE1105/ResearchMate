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
    if not isinstance(raw, dict):
        raise ValueError("本地模型设置格式错误。")
    return {k: v for k, v in raw.items() if k in _FIELDS and isinstance(v, str)}


def save(values: dict[str, str]) -> None:
    destination = path()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent, delete=False) as handle:
        temporary = Path(handle.name)
        os.chmod(temporary, 0o600)
        json.dump({k: v for k, v in values.items() if k in _FIELDS}, handle, ensure_ascii=False)
    try:
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
