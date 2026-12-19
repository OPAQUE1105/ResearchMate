"""任务生命周期及来源完整性检查。"""

from hashlib import file_digest
from uuid import uuid4

from core import database
from core.models import Mode, Task


def create_task(name: str, *, mode: Mode = "mock") -> Task:
    """同名任务也分配不同 ID。"""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("请输入任务名称。")
    return database.save_task(Task(uuid4().hex, name.strip(), mode))


def open_task(task_id: str) -> Task:
    """重开时核对托管文件；缺失时保留原记录，允许在文献页更换。"""
    task = database.load_task(task_id)
    for paper in task.papers:
        if paper.pdf_path:
            path = database.source_path(paper.pdf_path)
            try:
                with path.open("rb") as source:
                    digest = file_digest(source, "sha256").hexdigest()
            except OSError as exc:
                raise ValueError(f"找不到《{paper.title}》的 PDF，请恢复文件或重新上传。") from exc
            if digest != paper.sha256:
                raise ValueError(f"《{paper.title}》的 PDF 已改变，请核对来源并重新上传。")
    return task


def remove_task(task_id: str, *, confirmed: bool) -> None:
    if confirmed is not True:
        raise PermissionError("请先确认删除任务。")
    try:
        database.delete_with_uploads(task_id)
    except (OSError, ValueError) as exc:
        raise RuntimeError("任务记录已删除，部分上传文件未清理，请检查上传目录。") from exc
