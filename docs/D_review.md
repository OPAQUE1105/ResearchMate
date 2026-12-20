# D｜单次外发授权、逐句核对、审批与导出

**整合状态（2026-12-20，`main` @ `5a29575`）**　授权、逐句核对、审批、引用与 Word/BibTeX 导出已合入 `main`，由 A 的 SQLite 事务与任务快照、B 的 PDF 指纹和 C 的写作页共同使用。本页记录当前入口、授权接口、核对与导出规则、实测结果和展示材料。

- [x] **正式单次外发授权。** `review/consent.py` 实现 `preview_request`、`decide_consent`、`revoke_consent`、`consume_consent`、`consume_for_send`、`record_outcome`；`generation.consent` 兼容层转发至此。授权绑定任务、完整提示词、模型、地址、参数、草稿版本、证据与来源版本，并核验实际 HTTP 请求体和 PDF 文件指纹；允许后至多消费一次，拒绝、撤销、变化或重复发送均不会发出请求，失败不自动重试。
- [x] **逐句核对与人工审核。** 写作页「当前段落」提供「逐条核对原文」面板：每条中英文观点都要选择「支撑这条观点的摘录」和「原文支持程度」；全部「完全支持」、每条引用都关联到观点，跨篇比较覆盖指定论文后，才可「确认这段」。修改正文、引用或核对记录会递增版本并清除相关确认；重新核对并确认后才可再次导出。
- [x] **引用与导出。** 支持单段 Word / BibTeX 与整篇导出；整篇正文使用 APA 7 文内引用与参考文献、BibTeX 章节和「证据附录」（P##.## 观点、E## 摘录、支持程度、原文、来源版本与物理页码、双向回查）；导出前和生成文件过程中都复核最新快照与批准。模拟任务的「审核」阶段支持彩排稿预览、逐条审批和下载 Word 彩排稿。
- [x] **测试与交接。** 2026-12-20 执行 `.\.venv\Scripts\python.exe -m pytest -q tests`，**118 passed、95 subtests passed**（96.63 s）。授权、核对、审批失效、并发消费、文件变化、导出竞争与页面流程均有自动化用例；真实 HTTP 使用模拟响应。
- [ ] **展示电脑最终人工彩排。** D 的浏览器完整流程实测和共享视频早于 2026-12-20 合入的逐句核对与证据附录改动，需按当前 `main` 在展示电脑复测或重录；个人 PPT、视频和导出样稿在组内共享位置，尚未随仓库提交。

## 入口与当前页面

侧栏只有「任务管理 / 文献与摘录 / 写作 / 模型设置」四个工作区，没有独立的顶层「审核与导出」导航；`review/page.py` 的 `render(task_id)` 作为 `写作` 页真实模式的「整篇导出」阶段被调用。

- **模拟任务**：「写作」页阶段为「写作」/「审核」。写作阶段生成或手写草稿并保存；点底部「审核与导出」或切到「审核」阶段进入审核页。每条综述卡片可核对「逐条核对原文」、编辑正文、「批准此条」（正文改动时为「保存修改并重新审核」）或「拒绝此条」；全部通过后可「彩排稿预览」→「批准本次导出」→「下载 Word 彩排稿」。彩排稿使用简式编号引用（如 `[1，第2页]`），只包含已批准的综述，不包含单篇摘要和已拒绝内容；完整三篇样例预置核对与模拟批准以演示重开恢复。
- **真实任务**：「写作」页阶段为「编辑与确认」/「整篇导出」。
  - 逐段审核在「编辑与确认」的「当前段落」完成：可编辑中文与 English、对 AI 草稿「修改要求」→「预览修改请求」或「补生成英文」；「保存修改」递增版本、重置为待确认并清除核对与批准。下方「逐条核对原文」可「保存核对进度」；满足条件后「确认这段」，或「不采用本段」（保留在历史，不进入整篇正文）。「下载本段 Word」「下载本段参考文献 .bib」分别标明「未审核草稿 · 仅供单段核对」或「单段已确认 · 非整篇正式稿」；下载本段不会确认它，也不改变其他段落状态。
  - 「整篇导出」标题为「导出 Word」，仅导出已确认的 `synthesis` 正文段落；未确认段落显示状态与版本，并给出「回到待确认段落」。全部确认后先点「确认本次正文」，再显示「下载 Word」「下载整篇参考文献 .bib」和「查看整篇 BibTeX 代码」。页面打开时会先执行 `invalidate_stale`，若来源或正文变化使旧确认失效，重置受影响段落并提示「部分确认已失效，请重新核对来源。」。

## 正式授权接口（`review/consent.py`）

```python
from review import consent
from generation import live

consent.preview_request(request)             # pending：展示 live.payload(request)，不发送
consent.decide_consent(request, allow=True)  # allowed；allow=False 为 denied
result = live.send(request)                  # 内部先 consume_for_send(request, body)，提交后才 POST
# 拒绝路径：先 preview_request(new_request)，再 decide_consent(new_request, allow=False)
# 撤销路径：preview_request(new_request) 后 revoke_consent(task_id, request_id)
# 已消费后的结果：record_outcome(request, "received") 或 "failed"
# consume_consent(request) 等价于 consume_for_send(request, live.payload(request))
# denied / revoked / consumed 请求不能再次发送；重新发送须新 request_id 与新预览
```

- **请求指纹**：`_fingerprint` 校验草稿 ID/版本是否存在、任务模式与 ID、由当前任务重建的 `request_prompt`（`overview` / `search` 用 `reading_prompt`）、所选证据来源（`overview` 的来源是该论文全部可提取文字）。`request` 字段、实际请求体 `body` 与来源 `Paper` 列表一并计算 SHA-256。发送阶段（`consume_for_send`）还会核对涉及 PDF 的 SHA-256 指纹；`preview_request` / `decide_consent` 也核对任务论文、证据与草稿快照未变，变化即抛出 `PermissionError`。
- **状态与原子性**：允许的转移为 `pending → allowed / denied`、`pending / allowed → revoked`、`allowed → consumed`；`request_id` 不可复用，`decide_consent` 必须匹配预览指纹。许可和状态在 SQLite 写事务中检查并更新；PDF 提取与指纹核对放在写锁外，锁内重新读取任务并核对来源、许可状态和请求摘要。前端确认后，实际 HTTP 调用只在消费提交之后发生。
- **消费与结果**：消费后 `outcome` 记为 `unknown`；`record_outcome` 只接受 `consumed + unknown` 并改为 `received` 或 `failed`。`live.send` 在不跟随重定向的 POST 返回 200 时记 `received`，非 200 时记 `failed`；网络超时或进程退出不会触发重放，也不会自动重试。超时可能已计费，应先检查服务商记录再重新预览产生新请求编号。
- **界面约束**：`generation/live_ui.py` 的 `request_panel` 在开始预览时调用 `preview_request`，用户点击「仅同意本次发送」或「拒绝发送」时调用 `decide_consent`；输入、引用、模型或页面变化会撤销旧预览；「未完成的历史请求」可对遗留 `pending` / `allowed` 请求调用 `revoke_consent`。「模型设置」的「测试连接」使用独立预览，不写入任务外发授权记录。
- **其他发送入口**：写作生成、段落修改、补生成英文、整篇大意和 AI 搜索词扩展都走同一授权路径。生成草稿、修改段落和补生成英文以明确点击各自的操作按钮为本次授权。整篇大意来源为整篇 PDF 可提取文字，发送前单独确认。切到 AI 并点击「搜索」即授权本次搜索词与检索指令，仅此一次，不显示二次确认；本地搜索不外发。

## 逐句核对、审批与失效规则

- **按句拆分**（`core/claims.py`）：按中英文句末标点、换行拆分，保留小数点和缩写内的点；中英文句数相同时一一配对，不同时分别作为独立观点核对，不假定跨语言对应。用户可在正文中换行拆分复合观点。`checks_for` 在没有保存记录时提供初始拆分；`assign_checks` 保存核对进度时校验记录非空、观点文本与当前正文一致、引用属于本段且不重复，并把段落退回 `pending`、清除该段和整篇批准。
- **核对面板**（`review/check_ui.py`）：每句显示「观点 N」、中文/英文、按规则匹配的核对提醒（数值和单位、否定和方向、比较对象和基线、实验条件和适用范围，仅作提示）、多选「支撑这条观点的摘录」（显示来源版本与原文）和「原文支持程度」：未核对 / 完全支持 / 部分支持 / 无支持。选择「部分支持」或「无支持」时提示修订、补充原文或不采用。已确认段落锁定面板，可点「重新核对」把各句重置为未核对并撤回确认。
- **确认条件**（`claims.validate_checks(..., complete=True)` 与 `claims.coverage`）：所有观点均为「完全支持」且各至少关联一条摘录；本段引用集合必须全部被观点关联（不能留有未使用的引用）；若 `draft.required_papers` 非空（跨篇比较），实际引用还须覆盖全部指定论文且至少两篇。任一条件不满足时「确认这段」/批准按钮不可用，`review_draft(..., approve=True)` 抛出 `ValueError`，`approve_export` 抛出 `PermissionError`。
- **逐条批准**（`review/approval.py`）：`review_draft(task, draft_id, approve=True)` 生成 `Approval` 戳，绑定任务 ID、草稿字段（含版本、观点、中英文、引用与核对记录；空英文不参与）、来源论文与证据记录及 PDF 指纹；`approve=False` 将状态设为 `rejected`，该段不进入正文。`_replace_draft` 在编辑或重新核对时移除该段及整篇批准。
- **修改与失效**：`edit_draft` 在观点或引用变化时递增 `version`、退回 `pending`、清空 `checks`、改为手写来源并清除相关批准；`generation/page.py` 的保存修改同步更新英文并递增版本、清空核对与批准。`invalidate_stale` 重新核对所有已批准段落：正文、核对、引用、来源版本或 PDF 文件变化时只把受影响段落退回 `pending` 并清空核对，保留无关批准；最后批准也随正文快照重算。跨篇比较段的 `required_papers` 在修改时保留，修改请求不能删去必须覆盖的论文。

## 导出规则与文档内容

- **正文范围**：`approval.body` 只返回 `kind == "synthesis"` 且 `status != "rejected"` 的段落，单篇摘要和已拒绝段落不计入；正文为空或仍有未确认段落时阻止最终批准/导出。`approve_export` 要求所有纳入正文的段落已批准且逐条戳仍有效，生成最终 `Approval`，绑定任务名称与按正文顺序排列的逐段快照哈希；`can_export` 重新验证。`模拟任务` 的最终批准经由同一套 `review` 函数完成，彩排稿导出只允许 `mock` 任务。
- **发布前复核**：`export_docx` 检查 `.docx` 后缀与 `can_export`，写入临时文件后在 SQLite 写锁内重新读取最新快照并确认与导出前一致、仍可导出，再原子替换目标文件。`export_bib`、`export_draft_docx`、`export_draft_bib` 在生成后重新读取任务比较快照，变化即报错；单段下载检查草稿版本仍为请求的 `expected_version`，待审稿允许下载但标注「未审核草稿」，已确认稿必须有当前有效戳。
- **Word 结构**（`review/exporter.py`、`review/trace.py`）：标题；模拟任务标注「模拟模式 · 未调用外部模型」或「离线彩排稿」；单段导出附「未审核草稿 · 仅供单段核对」或「单段已确认 · 非整篇正式稿」。每段正文后附标签 `P01 · 段落 v1 · E01、E02、E03`，文内引用按 APA 7 作者-年份生成；同作者同年按作者、年份、题名、`paper_id` 排序加 a/b/c 后缀；作者达到 20 人及以上使用省略规则；缺失字段不编造。参考文献使用悬挂缩进，随后是「BibTeX」章节（与 `.bib` 一致的条目）和「证据附录」。模拟彩排稿使用简式编号引用与编号参考文献，不生成 BibTeX 章节。
- **证据附录**：位于文档末尾独立页，开头说明 P 表示正文段落、小数点后编号表示段内观点、E 表示原文摘录、支持程度来自审核记录。「观点与依据」逐条列出 `P01.01 → E01、E02 · 完全支持` 及中英文观点；「原文摘录」逐条列出 `E01 · 论文题名`、`作者, 年 · 来源 v1 · PDF 第 2 页（物理页码） · 关联观点 P01.01、P02.01`（摘要证据标注「摘要（无物理页码）」）与原文。未分配到任何观点的摘录标为「尚未分配到观点」。网页「查看本次正文」的预览与 Word 共用同一 `trace.build` 结果。
- **BibTeX**（`review/citation.py`、`review/exporter.py`）：引用键由第一作者姓氏、年份、题名与 DOI/URL/题名的哈希及 `paper_id` 稳定生成；转义特殊字符，处理 ACL DOI 与 arXiv `eprint`，按字段推断 `article` / `inproceedings` / `misc`。单段 `.bib` 只含该段引用，整篇 `.bib` 与 Word 中条目和顺序一致。

## 自动化测试与实测记录

2026-12-20 在仓库根目录执行 `.\.venv\Scripts\python.exe -m pytest -q tests`：**118 passed、95 subtests passed（96.63 s）**。三篇演示 PDF 就绪时 `test_generation.py` 与 `test_integration.py` 的依赖演示 PDF 用例通过；缺少 PDF 时 2 项跳过；非 Windows 系统跳过 DPAPI 测试。真实 HTTP 调用均以模拟响应替代，不需要密钥、不产生费用。

| 场景 | 实测与证据 | 状态 |
|---|---|---|
| 拒绝、撤销、参数/提示词或请求体变化 | 模拟 HTTP 调用次数为 0；`test_review.py::test_atomic_consent`、`test_generation_live.py::test_no_send` 等通过 | 通过 |
| 已授权重复发送或并发消费 | 至多 1 次调用；两个线程同时消费同一 `allowed` 许可时只有一个成功，另一个得到拒绝；旧快照不能回写 | 通过 |
| 调度/重试与失败结果 | 超时、非 200、响应不完整均不自动重发；`record_outcome` 只接受消费后未知状态 | 通过 |
| 逐句核对：部分支持、无支持、未核对、缺摘录关联 | 批准与导出均被阻止；保存核对进度与重新核对重置状态；修改正文使版本递增、旧批准失效 | 通过 |
| 中英文句数不一致 | 分别生成独立核对项，不能只核对其中一种语言 | `test_evidence_chain.py` 通过 |
| 跨篇比较覆盖 | 三篇论文的综述只引用两篇时，生成解析与审批阶段均拒绝；`required_papers` 与逐条链接保留到 Word | 通过 |
| 来源版本或 PDF 文件变化 | 旧证据保留但标为旧版，受影响批准失效，无关批准保留；缺失或指纹不符阻止发送/导出 | `test_review.py::test_stale_source`、`test_core.py`、`test_generation_live.py` 通过 |
| 单段导出与待审限制 | 待审稿可下载但标「未审核草稿」；已确认稿校验有效戳；版本变化时拒绝旧版本；单段 BibTeX 与 Word 引用键一致 | `test_review.py` 相关用例通过 |
| 整篇导出与竞态 | 批准后导出 Word/BibTeX；空正文或有待确认段落阻止；生成期间任务变化会拒绝发布；`test_review_page`、`test_review_full_pdf_and_unsaved_edits` 通过 | 通过 |
| 模拟彩排与恢复 | 完整三篇样例重启后保留两条批准、页码 `[2, 13, 1]`；Word 含正文与证据原文；`test_three_paper_rehearsal_after_restart` 通过 | 通过 |
| 真实素材三篇定版 PDF | 演示 PDF 已通过 `fetch_papers.py` 校验，三条证据分别在第 2、13、1 页回查，3/3 通过；自动化由 `test_integration.py` 覆盖 | 自动化通过 |
| 真实浏览器完整流程 | 见下方 2026-12-19 记录；该次记录早于逐句核对与证据附录改动 | 历史记录，当前版本待复测 |

测试命令：

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests
```

## 演示材料与历史记录

**AI 辅助开发纠错**　初版切换默认审核入口时破坏了 A 的离线 UI 用例。处理方式是恢复原入口，并补充正式页面集成用例，重新运行全量测试后通过。该记录与自动化结果均由 AI 辅助整理，现场人工验收、Word 桌面排版检查和其他成员独立启动仍待完成。

**组内共享材料（不在本仓库）**　本地共享目录 `ResearchMate_D_正式交付/` 中保存：

- `D_实际导出样稿.docx`：由正式导出 API 生成，使用明确标注的合成 PDF 示例；中文正文与 APA 文内引用可编辑，已用 python-docx 重读并启动 Microsoft Word 打开。
- `D_答辩展示.pptx`：两页设计与实测展示。
- `D_离线操作演示.webm`：56 秒静音操作画面，包含合成样例、来源回查、手工综述、审核、修改拦截、重新批准和下载 Word；当时尚无逐句核对面板。
- `D_三篇论文实际导出.docx`、`D_三篇论文完整操作演示.webm`：2026-12-19 使用本机三篇多模态空间智能论文的浏览器复测产物与操作演示（含 Word 打开画面，静音）。

**2026-12-19 三篇本机论文浏览器复测（早于当前逐句核对/证据附录）**　按 D 的要求，在原定视频物理论文尚无法下载时，使用本机已有三篇论文主题「多模态空间智能」：Caffagni 等，*The Revolution of Multimodal Large Language Models: A Survey*（Findings of ACL 2024）；Yang 等，*Thinking in Space: How Multimodal Large Language Models See, Remember, and Recall Spaces*（CVPR 2025）；Gu 等，*ConceptGraphs: Open-Vocabulary 3D Scene Graphs for Perception and Planning*（ICRA 2024）。在真实任务页面通过浏览器逐篇上传本地 PDF、核对书目、保存物理第 1 页证据，三条均通过原文校验；预览跨篇请求后明确拒绝发送，手工撰写涵盖三篇来源的综述，逐条审核并批准最终导出。修改正文后下载按钮消失，再次批准后下载新版 DOCX。Microsoft Word 实际打开显示中文正文与三条参考文献，文档结构可编辑；本机 Word 未激活，无法在该应用内验证保存修改。未调用真实模型。部分会议书目信息未填入导入表，参考文献保留已知作者、标题、年份和有效 DOI（如有）。该记录的历史界面和导出不包含 2026-12-20 合入的逐句核对记录与证据附录，不能作为当前版本的最终验收；展示前应按当前 `main` 重新走查。
