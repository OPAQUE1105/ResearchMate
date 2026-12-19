import os
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
DEMO_FILE = ROOT / "samples" / "demo.json"
DATA_DIR = ROOT / "data"


def load_settings() -> dict[str, str]:
    """进程环境优先，空值可显式禁用 .env 中的设置。"""
    values = dotenv_values(ROOT / ".env", interpolate=False, encoding="utf-8-sig")
    settings = {}
    for key in ("QWEN_API_KEY", "QWEN_MODEL", "OPENALEX_API_KEY"):
        value = (os.getenv(key, values.get(key)) or "").strip()
        if value:
            settings[key] = value
    return settings
