# A ｜系统框架、数据管理、最终整合

**你负责把四个人的代码组装成一套能在展示电脑上运行的程序，并组织彩排。**

- [ ] **交给 B、C、D 一套开发基础。** 维护共享仓库和 Streamlit 导航，将样例任务接入真实数据读写接口。约定任务、论文、证据、草稿和审批记录的 ID 与版本字段。
- [ ] **交付任务管理页面和 SQLite 数据库。** 支持创建、保存、切换和重开任务。不同任务的数据相互隔离。
- [ ] **交付可运行的演示版。** 合并 B、C、D 的代码，在展示电脑上从空任务走到 Word 导出。准备一个空任务和一个可恢复的完整任务，标记演示版本，写好启动和重置说明。
- [ ] **交付架构图、恢复测试记录和最终 PPT。** 实测重启前后哪些数据得到保留。收齐 B、C、D 的展示页，补上架构选择和相对 Assignment 2 的变化。核对 Canvas 场次，组织彩排，在本组展示开始前上传 PPT 和 D 的视频。

**验收**　另一位组员按说明能独立启动系统。重启后，原任务的论文、证据、草稿和审批状态都能恢复，新任务中没有旧数据。

**上台讲 2 分钟**　介绍用户需求、架构取舍和恢复测试，演示新建任务。

## 本模块接口

页面入口为 `render(task_id: str) -> None`。请使用 [共享模型](../core/models.py)，按 [接口约定](README.md) 实现以下函数。

- [core/config.py](../core/config.py)　`load_settings`
- [core/database.py](../core/database.py)　`init_db`、`list_tasks`、`load_task`、`save_task`、`delete_task`
- [core/task_manager.py](../core/task_manager.py)　`create_task`、`open_task`、`remove_task`

## 开发与交接

- 模块 [core](../core/)，入口 `page.py`，分支建议 `feature/core`
- 测试 [test_core.py](../tests/test_core.py) · [接口约定](README.md) · [全组分工](../README.md)

| 场景 | 操作与输入 | 预期 | 实测与证据 | 状态 |
|---|---|---|---|---|
| 正常流程 | | | | 待测 |
| 异常与恢复 | | | | 待测 |

- 版本、运行方法、交接对象与文件位置：
- 设计选择、备选方案与理由：
- AI 编程建议、人工修正和复测结果：
- 演示步骤、限制与备用方案：
