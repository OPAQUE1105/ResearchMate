# D ｜外发授权、人工审核、Word 导出和录屏

**你负责控制哪些内容可以发给模型、哪些观点可以进入最终文档，并录制全组备用演示视频。**

- [ ] **交给 C 授权组件和校验接口。** 展示 C 提供的模型、指令和待发送片段，支持允许、拒绝和发送前撤销。后端确保一次许可只用于当前请求，内容或模型改变后须重新授权。
- [ ] **交付审核页面。** 使用 B 提供的来源和 C 提供的证据 ID，让用户从观点回查原文、编辑并逐条审核。正文或关联证据变化后，相关批准失效。拒绝外发后仍能手动写作。
- [ ] **交付 Word 导出功能和样稿。** 只允许导出当前已批准版本。用 python-docx 生成中文正文、文内引用和 APA 第七版参考文献，实际用 Word 打开检查排版与可编辑性。
- [ ] **交给 A 测试记录、展示页和备用视频。** 与 C 测试拒绝、重复发送和修改后导出。用整合版录制从导入论文到打开 Word 的完整短视频，确认能离线播放，画面中没有密钥。

**验收**　拒绝后模型调用为 0 次，同一授权重复提交最多发送 1 次。修改已批准观点后系统阻止导出，重新批准后能打开更新的 Word 文档。

**上台讲 3 分钟**　演示证据回查、修改后拦截、重新批准和导出。用最后 1 分钟讲一个 AI 辅助开发的纠错案例及剩余问题。

## 本模块接口

页面入口为 `render(task_id: str) -> None`。请使用 [共享模型](../core/models.py)，按 [接口约定](README.md) 实现以下函数。

- [review/consent.py](../review/consent.py)　`preview_request`、`decide_consent`、`revoke_consent`、`consume_consent`
- [review/approval.py](../review/approval.py)　`create_manual_draft`、`edit_draft`、`review_draft`、`invalidate_stale`、`approve_export`、`can_export`
- [review/citation.py](../review/citation.py)　`format_citation`、`format_reference`
- [review/exporter.py](../review/exporter.py)　`export_docx`

## 开发与交接

- 模块 [review](../review/)，入口 `page.py`，分支建议 `feature/review`
- 测试 [test_review.py](../tests/test_review.py) · [接口约定](README.md) · [全组分工](../README.md)

| 场景 | 操作与输入 | 预期 | 实测与证据 | 状态 |
|---|---|---|---|---|
| 正常流程 | | | | 待测 |
| 异常与恢复 | | | | 待测 |

- 版本、运行方法、交接对象与文件位置：
- 设计选择、备选方案与理由：
- AI 编程建议、人工修正和复测结果：
- 演示步骤、限制与备用方案：
