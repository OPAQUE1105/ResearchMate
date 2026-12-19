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

### 交付补充

本地共享材料目录 `ResearchMate_D_正式交付/`：
- `D_实际导出样稿.docx`：在浏览器实际点击导出，内容为重新审批后的修订观点，已用 python-docx 重读并启动 Microsoft Word 打开。
- `D_答辩展示.pptx`：两页设计与实测展示。
- `D_离线操作演示.webm`：56 秒实际操作画面序列，包含合成样例、来源回查、手工综述、审核、修改拦截、重新批准和下载 Word。静音，使用合成数据，未连接外部模型。尚需完整三篇论文导入至 Word 图形界面的录屏。

浏览器实测：第一次批准后可下载，修改后下载按钮计数为 0，再批准后生成新 Word。样稿包含修订文字和 APA 文内引用。

### 三篇本地发表论文完整流程复测（2026-12-19）

按组员 D 的要求替换无法下载的定版素材，使用本机已有的三篇论文，主题为多模态空间智能：

- Caffagni 等，The Revolution of Multimodal Large Language Models: A Survey，Findings of ACL 2024。
- Yang 等，Thinking in Space: How Multimodal Large Language Models See, Remember, and Recall Spaces，CVPR 2025。
- Gu 等，ConceptGraphs: Open-Vocabulary 3D Scene Graphs for Perception and Planning，ICRA 2024。

在整合版真实任务页面，通过浏览器逐篇上传本地 PDF、核对书目、保存物理第 1 页证据，三条均通过原文校验。预览跨篇请求后明确拒绝发送，手工撰写涵盖三篇来源的综述，逐条审核并批准最终导出。修改正文后下载按钮消失，再次批准后下载新版 DOCX。Microsoft Word 实际打开显示中文正文与三条参考文献，文档结构可编辑；本机 Word 未激活，无法在该应用内验证保存修改。未调用真实模型。部分会议书目信息未填入导入表，参考文献保留已知作者、标题、年份和有效 DOI（如有）。

交付文件：`D_三篇论文实际导出.docx`、`D_三篇论文完整操作演示.webm`（实际操作截图序列制作，含实际 Word 打开画面，静音）。材料保存在组内待共享的 `ResearchMate_D_正式交付/`。此前两项依赖原定视频物理论文的测试仍跳过。
