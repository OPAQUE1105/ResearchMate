import os
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
DEMO_FILE = ROOT / "samples" / "demo.json"
DATA_DIR = ROOT / "data"


def load_settings() -> dict[str, str]:
    """用户设置优先，其次为进程环境与本机 .env。"""
    values = dotenv_values(ROOT / ".env", interpolate=False, encoding="utf-8-sig")
    settings = {}
    for key in ("QWEN_API_KEY", "QWEN_MODEL", "QWEN_WORKSPACE_ID", "OPENALEX_API_KEY", "LLM_PROVIDER", "TONGJI_API_KEY", "TONGJI_MODEL", "CUSTOM_API_KEY", "CUSTOM_MODEL", "CUSTOM_API_URL"):
        value = (os.getenv(key, values.get(key)) or "").strip()
        if value:
            settings[key] = value
    from core.model_settings import read
    settings.update(read())
    return settings
