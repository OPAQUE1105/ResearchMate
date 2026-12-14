from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO_FILE = ROOT / "samples" / "demo.json"
DATA_DIR = ROOT / "data"


def load_settings() -> dict[str, str]:
    """读取本机环境配置，缺失项不返回。密钥仅供后端使用。"""
    raise NotImplementedError("core.config.load_settings 尚未实现")
