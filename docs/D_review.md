# D｜外发授权、人工审核与最终导出

## 交接

分支 `feature/review`，基于 A、B、C 已合并的 main。启动方式 `python -m streamlit run app.py`，真实任务直接进入「审核与导出」，模拟任务关闭侧边栏「使用离线审核与导出」即可使用正式审核页。保留 A 的原彩排入口。

### C 的授权接口

```python
from review import consent
from generation import live

consent.preview_request(request)  # pending: 展示 live.payload(request)
consent.decide_consent(request, allow=True)  # allowed
result = live.send(request)  # 内部原子消费，成功后至多发一次
# 拒绝路径：preview_request(new_request) 后 decide_consent(new_request, allow=False)
# 撤销路径：preview_request(new_request) 后 revoke_consent(task_id, request_id)
# denied / revoked / consumed 请求不能再次发送，重新预览须新 request_id
```

原 `generation.consent` 兼容导入路径已转发至正式接口。请求绑定任务、完整 prompt、模型、地址、参数、证据来源及版本。SQLite 写事务完成检查与消费，消费提交后才允许 HTTP 调用。请求失败不自动重试。拒绝后可以在写作页或审核页手工创建观点。

## 设计与验收

逐条审批记录绑定正文、草稿版本、证据及文献快照。最终批准还绑定任务名称及纳入正文的逐条批准顺序。修改正文或来源使审批失效，最终导出前再次检查；生成临时 Word 后在 SQLite 写锁内读取最新任务并确认快照，再原子替换目标文件。逐条审核可以定位论文、页码、原文及下载对应 PDF。导出仅纳入未拒绝的综述观点，生成中文正文、APA 文内引用与参考文献。

| 场景 | 实测 | 状态 |
|---|---|---|
| 拒绝、撤销、参数或 prompt 变化 | Mock HTTP 调用次数为 0 | 通过 |
| 已授权重复发送 | Mock HTTP 调用一次；再次调用被拦截 | 通过 |
| 两个并发消费请求 | 一个 consumed、一个 blocked | 通过 |
| 编辑已批准正文 | 版本递增，导出被拦截 | 通过 |
| 重新批准并导出 | python-docx 重新打开，正文包含修订观点 | 通过 |
| 来源版本变化 | 旧审批失效，不能导出 | 通过 |
| 正式审核页面 | Streamlit AppTest 完成逐条批准与最终批准 | 通过 |
| 全组合并回归 | 85 passed、2 skipped、35 subtests passed | 通过 |
| 三篇定版 PDF 的真实素材彩排 | 下载时 SSL / 内容不完整，尚未完成 | 待测 |

测试命令 `python -m pytest -q`。跳过两项依赖下载定版 PDF 的测试。真实调用相关测试均使用模拟 HTTP 响应，无密钥、无实际费用。

## 演示与材料

- D_实际导出样稿.docx：由正式导出 API 实际生成，使用明确标注的合成 PDF 示例。中文正文与 APA 文内引用可编辑。
- 正式审核页：逐条回查原文 → 保存修改 → 检查导出被拦截 → 逐条重新批准 → 最终批准 → 下载 Word。
- AI 辅助开发纠错：初版切换默认审核入口导致 A 原离线 UI 测试失败，恢复原入口并补充正式页面集成用例，复测通过。
- 正式三篇素材的最终彩排及实际 Word 图形界面检查需确认，在组内共享位置补充录屏和演示文件。
