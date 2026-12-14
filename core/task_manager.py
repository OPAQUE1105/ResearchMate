"""接口约定见 docs/README.md，业务逻辑待实现。"""

from core.models import Mode, Task


def create_task(name: str, *, mode: Mode = "mock") -> Task:
    """生成任务 ID 并保存新任务。"""
    raise NotImplementedError("core.task_manager.create_task 尚未实现")


def open_task(task_id: str) -> Task:
    """打开任务并核对托管来源文件。"""
    raise NotImplementedError("core.task_manager.open_task 尚未实现")


def remove_task(task_id: str, *, confirmed: bool) -> None:
    """仅在确认后删除任务及本任务独占文件。"""
    raise NotImplementedError("core.task_manager.remove_task 尚未实现")
