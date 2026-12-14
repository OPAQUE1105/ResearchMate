"""接口约定见 docs/README.md，业务逻辑待实现。"""

from pathlib import Path
from core.config import DATA_DIR
from core.models import Task


def init_db(path: Path = DATA_DIR / "researchmate.sqlite3") -> None:
    """初始化本次运行使用的数据库，重复执行不清空数据。"""
    raise NotImplementedError("core.database.init_db 尚未实现")


def list_tasks() -> list[tuple[str, str]]:
    """列出任务 ID 与名称。"""
    raise NotImplementedError("core.database.list_tasks 尚未实现")


def load_task(task_id: str) -> Task:
    """按 ID 读取完整快照，找不到时抛出 KeyError。"""
    raise NotImplementedError("core.database.load_task 尚未实现")


def save_task(task: Task) -> Task:
    """按 revision 原子保存并返回新版本，拒绝过期写入及回滚已消费授权。"""
    raise NotImplementedError("core.database.save_task 尚未实现")


def delete_task(task_id: str) -> None:
    """删除已由用户确认的任务，隔离其他任务。"""
    raise NotImplementedError("core.database.delete_task 尚未实现")
