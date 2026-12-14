"""接口约定见 docs/README.md，业务逻辑待实现。"""

from pathlib import Path


def export_docx(task_id: str, destination: Path) -> Path:
    """重读最新任务，导出前和发布前核验批准，未批准抛出 PermissionError，成功返回文件路径。"""
    raise NotImplementedError("review.exporter.export_docx 尚未实现")
