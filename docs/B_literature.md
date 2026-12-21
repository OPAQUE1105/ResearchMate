# B ｜文献检索、PDF 阅读、证据提取

**整合状态（2026-12-20，`main` @ `5a29575`）**　文献模块已接入 A 的 SQLite 任务快照、C 的写作页和 D 的核对/导出。本页记录 B 的交付状态、接口、实测结果和演示材料。

**你负责从找到论文到保存可回查的原文。C 用你的证据生成内容，D 用你的数据核对引用。**

- [x] **交付文献检索和导入页面。** 「文献与摘录」→「文献库」支持 OpenAlex 关键词检索并「加入文献库」、用 Crossref 核对 DOI 并「采用 Crossref 书目」、手动录入或上传本地 PDF（自动预填书目线索）。检索失败时仍可上传本地 PDF 并继续。
- [x] **交付 PDF 阅读和证据选择功能。** 用 PyMuPDF 按物理页提取文字，保留空白页，无文本层时给出提示；「PDF 阅读」中用「原句摘录」读取选区或手动粘贴「选取的原文」，可「保存证据」或仅保存批注；「摘录库」可按任务、类型、来源论文和关键词筛选并回查原文；「整篇大意」与「AI 找原句」（同意后发送搜索词）已接入。
- [x] **交给 C、D 一套演示材料。** 三篇定版原文的获取脚本和三篇证据样例已备齐，包含论文 ID、版本、作者、年份、题名、DOI、证据 ID、物理页码和原文；三条证据已核对 3/3 可回查，PDF 页 2、13、1 与各自原文一致。可从 `E-VIDPHYS-01` 开始联调。
- [x] **交给 A 定位测试记录。** 逐条对照 PDF 的记录见下表：三篇演示论文 3/3 正确定位；页码与文本层、来源变更、断网导入和缓存失效均有自动化测试。本页同时记录按页提取的理由与局限。
- [ ] **交给 A 展示页（1–2 页 PPT）。** 展示材料由组员在组内共享位置汇总，尚未随仓库提交；本页的检验记录与演示步骤可直接作为素材。

**验收**　从任意一条已保存证据都能回到正确论文和页码，找到相同原文。断网后仍能导入本地 PDF 并保存证据。

**上台讲 2.5 分钟**　演示搜索、导入、摘取原文和页码回查，展示定位结果。

## 本模块接口

页面入口为 `render(task_id: str) -> None`，使用[共享模型](../core/models.py)，按[接口约定](README.md)实现。核心函数与页面辅助函数如下：

- [literature/openalex.py](../literature/openalex.py)　`search_papers(query, *, limit=10) -> list[Metadata]`
- [literature/crossref.py](../literature/crossref.py)　`lookup_doi(doi) -> Metadata | None`
- [literature/pdf_parser.py](../literature/pdf_parser.py)　`extract_pages`、`page_text`、`open_paper_pdf`、`verify_paper_file`、`paper_texts`、`read_paper_page`、`suggest_pdf_metadata`、`import_pdf_bytes`、`import_paper`、`replace_paper_bytes`、`replace_paper`
- [literature/evidence.py](../literature/evidence.py)　`create_evidence`、`create_abstract_evidence`、`resolve_evidence`、`request_evidence`、`distinct_evidence`
- [literature/reading.py](../literature/reading.py)　`reading_prompt`、`request_for`、`parse_result`、`local_terms`、`rank`、`passages`
- [literature/annotations.py](../literature/annotations.py)　`save_mark`、`add`、`promote`、`demote`、`update_note`、`update_evidence_note`、`delete`、`for_paper`、`search_index`
- 页面辅助：`literature/page.py`（`render`、`excerpts`、`open_annotation`、`annotation_search_results`）、`literature/library.py`（`render_library`、`save_task`）、`literature/reading_ui.py`（`search_box`、`overview`、`find_sentences`）、`literature/notes_ui.py`（备注编辑）

## 开发与交接

- 模块 [literature](../literature/)，入口 `page.py`
- 测试 [test_literature.py](../tests/test_literature.py)（20 项）· [test_integration.py](../tests/test_integration.py) · [test_generation_live.py](../tests/test_generation_live.py) · [接口约定](README.md) · [全组分工](../README.md)
- 全量回归：2026-12-20 在仓库根目录执行 `.\.venv\Scripts\python.exe -m pytest -q tests`，**118 passed、95 subtests passed**（96.63 s）。测试使用临时目录与模拟 HTTP，不联网、不写入本机 `data/`。

| 场景 | 操作与输入 | 预期 | 实测与证据 | 状态 |
|---|---|---|---|---|
| 三篇真实论文的证据回查 | 以本页记录的 PDF 版本和 `E-VIDPHYS-01/02/03` 创建并回查证据 | 指纹匹配，原文在同一物理页可见 | 3/3 条通过。分别核对第 2、13、1 页的文字和版面；`test_integration.py` 的独立进程重开用例断言页码顺序为 `[2, 13, 1]` | 已复测通过 |
| 页码与文本层 | 用三页测试文件，其中第二页空白；另用无文本 PDF；上传损坏或无文本层文件 | 保留物理页号，错页、页码 0 和无文本文件给出提示，不保存无效来源 | `test_literature.py` 相关用例通过 | 后端通过 |
| 来源变化、版本与任务归属 | 改动已登记 PDF、提升来源版本、替换 PDF，或从另一任务请求证据 | 拒绝失效或跨任务证据；旧证据保留并标为旧版；相关批准失效 | 模块测试与 `test_review.py::test_stale_source` 通过 | 后端通过 |
| 真实在线检索与核对 | 匿名搜索 `Synthesizing scientific literature with retrieval-augmented language models`，将同名结果加入文献库后核对 DOI | 显示真实候选，加入任务，并呈现可确认的书目 | 实测记录：OpenAlex 返回 10 条，选中同名记录并加入；Crossref 返回 `10.1038/s41586-025-10072-4` 的书目，页面显示「采用 Crossref 书目」按钮。自动化回归以桩替代网络 | 真实 API 实测通过（记录保留） |
| 检索失败与本地导入 | 模拟 OpenAlex 无法连接，继续上传带文本层的 PDF，摘录和回查 | 搜索错误与本地功能各自处理 | 上传、保存和回查通过 | 模拟网络故障通过 |
| 本地页面导入与回查 | 从文献页上传 PDF，用指定物理页原文创建证据，切到另一页再点击回查 | 能回到保存页，显示该页与保存的原文 | Streamlit AppTest 通过，整条路径使用本地 PDF | 会话联调通过 |
| PDF 文本缓存与文件变化 | 保持来源版本读取 `paper_texts`，再移走或替换 PDF | 缓存只复用同一文件状态与指纹；文件变化或缺失立即失效并拒绝 | `test_generation_live.py::test_pdf_text_cache_rejects_missing_or_replaced_file` 通过 | 自动化通过 |
| 本地重开任务 | A 接入 SQLite 后，由独立进程打开三篇演示论文任务；AppTest 跨会话上传 PDF 并审核 | 论文、证据、核对与批准可以恢复并回查 | [A 联调记录](A_core.md) 中 3 条摘录均能定位；`test_integration.py::test_uploaded_pdf_to_word_across_browser_sessions` 通过 | 本地通过；课堂现场断网待测 |
| 真实任务从上传 PDF 到导出 | 上传 PDF 创建证据，写作、核对、整篇导出（模拟模型响应） | 导出文档包含第 2 页标注与原句 | `test_generation_live.py::test_from_uploaded_pdf_to_word_without_confirming_by_download` 通过 | 自动化通过 |

## 演示题目与 C、D 交接

**AI 生成视频的物理一致性评测方法比较**

比较三篇论文使用的评测证据，包括对照规则判断、从视频量测物理量，以及对照仿真轨迹。三篇使用各自的任务、模型和评分体系，综述比较它们能发现的错误以及各自的测量条件。

| 证据 ID | 论文与锁定版本 | PDF 物理页 | 可支撑的内容 | 本地文件名 |
|---|---|---:|---|---|
| `E-VIDPHYS-01` | Cui 等，PhysQ2QBench，2026 年 arXiv v1 | 2 | 自由落体示例从释放时刻计时，检验下落位移随时间平方变化。课堂优先展示同页图 2 | `physq2qbench-cui-2611.40807v1.pdf` |
| `E-VIDPHYS-02` | Gu 等，PhyWorldBench，ICLR 2026，arXiv v3 | 13 | 分别用提示词与画面匹配、动作与物理规律匹配来评估视频 | `phyworldbench-gu-2507.13428v3.pdf` |
| `E-VIDPHYS-03` | Su 等，VidPhysOracle，2026 年 arXiv v1 | 1 | 将生成结果与物理仿真产生的参考轨迹对比 | `vidphysoracle-su-2612.11319v1.pdf` |

- 在仓库根目录运行 `.\.venv\Scripts\python.exe .\samples\papers\video-physics\fetch_papers.py`，脚本会从 arXiv 获取三篇定版 PDF、校验 SHA-256 并存入 `samples/papers/video-physics/`。已就绪且校验通过的文件会跳过，指纹不符会报错。也可从版本链接下载并按上表命名。[PhysQ2QBench PDF](https://arxiv.org/pdf/2611.40807v1) · [PhyWorldBench PDF](https://arxiv.org/pdf/2507.13428v3) · [VidPhysOracle PDF](https://arxiv.org/pdf/2612.11319v1)
- [交接样例](../samples/papers/video-physics/video-physics-evidence.json) 随仓库提供，可按共享 `Task`、`Paper`、`Evidence` 结构读取；[根目录同名副本](../samples/video-physics-evidence.json) 内容相同。三条记录使用真实原文，`mode: mock` 用于开发联调，样例草稿列表为空。原文由组员从 arXiv 下载到本机；PDF 不提交，`.gitignore` 只保留 `fetch_papers.py` 与 JSON。[arXiv 转载说明](https://info.arxiv.org/help/license/reuse.html)
- 页码从 PDF 文件的第一页起算（物理页，1-based），保存原文和来源指纹。回查时先验证指纹，再从同一份 PDF 字节读取指定页。若文件改变，需要重新确认来源。原文匹配允许页面换行和空白差异，保存用户选择的文本；去重时忽略空白差异，同一论文、版本和页中的相同原文只保存一次。
- PDF 文本按 `(路径, sha256, 版本, 文件状态戳)` 缓存（最多 12 份），只缓存不可变页文本；文件缺失或替换后立即失效，不在线程间共享 PyMuPDF 文档。上传的 PDF 复制到 `data/uploads/` 并登记相对路径与指纹；演示 PDF 保留在 `samples/papers/video-physics/`。替换 PDF 或修改书目递增 `Paper.version`，旧版证据保留但标为「旧版」，相关批准和确认失效。

## 当前界面与操作

- **入口**：侧栏「文献与摘录」默认显示「文献库」，页签有「文献库」「摘录库」；从任务文献点「打开」后才出现「PDF 阅读」页签。普通应用没有「载入三篇演示论文」按钮（该按钮仅用于旧会话预览）；模拟任务在「任务管理」点「载入三篇论文和原文证据」，真实任务在「文献库」→「导入论文」上传 PDF。
- **文献库**：左列「检索论文」输入 OpenAlex 关键词 →「搜索 OpenAlex」→ 选择结果并预览摘要 →「获取 PDF 并加入文献库」或只保存书目；「任务文献」列出论文标题、书目与状态，提供「打开」「管理」/「附加 PDF」。右列「导入论文」上传本地 PDF 后读取 PDF 属性与首页书目线索（题名、作者、年份、DOI），可补填并「核对 DOI」；Crossref 有结果时显示「采用 Crossref 书目」→ 再点「导入 PDF」。重复 DOI、来源链接或相同 PDF 指纹会被拒绝。
- **管理文献**：「管理」中可修改书目、附加或「替换本地 PDF」、再次「核对 DOI」，点「保存文献」递增来源版本；界面会提示受影响的旧版证据需要重新摘录。未附 PDF 的检索文献可稍后「附加 PDF」。
- **PDF 阅读**：左侧显示原页（支持跳转、命中高亮和批注画线），右侧为阅读工具与「标记原文」。工具为「原句摘录」「整篇大意」「AI 找原句」：
  - 「原句摘录」：在 PDF 中选字或粘贴到「选取的原文」，核对「摘录所在页」，可填「备注（可选）」。点「保存证据」加入证据库并画线；「画线并保存批注」只保存批注，不进入证据库。下方批量用「保存证据」保存勾选摘录；「用证据写作」跳到写作页。页面提供「查看第 N 页纯文本」方便核对。
  - 「整篇大意」：可手写并「保存大意」；真实任务可点「生成整篇大意」，先预览并「仅同意本次发送」，此时会发送该 PDF 全部可提取文字；结果可「采用到编辑框」再修改保存。大意属于 `Overviews`，与原文证据分开保存，不作为引文进入写作或导出。
  - 「AI 找原句」：输入问题后先在本地按关键词返回原句；真实任务可同意后把搜索词和检索指令发给模型扩展检索词，拒绝时继续显示本地结果。命中项显示「PDF 第 N 页」和「保存并定位原文」。
- **摘录库**：「任务范围」「摘录类型」（全部 / 原句摘录 / 整篇大意）「来源论文」筛选与关键词搜索；显示摘录条数与论文数。证据项可「查看原文」（跳回 PDF 对应页并定位原文）或编辑「我的备注」；整篇大意可「编辑大意」。备注在写作用语搜索中也可检索，匹配但未入证据库的批注单独列在「匹配的批注（未入证据库）」。来源版本变化后条目会标注「来源已变更」并禁用回查。
- **摘要与开放 PDF** 切换检索结果时展示 OpenAlex 提供的摘要，缺失时给出提示。摘要只用于初筛，不自动成为证据。标有「开放 PDF」的结果提供公开 HTTPS 直链。点击「获取 PDF 并加入文献库」可一并保存书目和文件，也可点「仅保存书目」。已入库且缺文件时，重新选中该检索结果并点「一键获取 PDF」即可补上文件，保留原书目。系统优先尝试首选开放版本，下载失败时最多再试两个公开来源。文件上限为 50 MB，需含可提取的文本。无直链或下载失败时，仍可保存书目并附加本地文件。
- **书目检索配置**：OpenAlex 基础检索可匿名使用。需要自己的请求额度时，在项目根目录的 `.env` 或环境变量中设置 `OPENALEX_API_KEY`（该变量不由「模型设置」页面管理）。[OpenAlex 认证说明](https://help.openalex.org/api/authentication/)
- **布局与配色**：沿用第一次作业 UI-02、UI-03 的原型与 `literature/workspace.css`。

## 按页提取的理由与局限

选择按物理页提取而不是按段落或检索片段，是因为证据回查需要稳定的位置坐标：同一证据同时记录 `paper_id`、`paper_version`、物理页码、原文和 PDF 指纹，界面和 Word 证据附录都能回到同一页并高亮原文。PyMuPDF 按原始文本顺序读取并把印刷连字展开为普通字符；保存时把页面文本归一化（NFKC 与空白折叠）后映射回原始子串，因此 PDF.js 选区的换行和连字差异不会导致保存失败。

局限：只支持带文本层的 PDF，扫描件会提示无文本层；跨页或跨栏的句子需要分别摘录；物理页码与期刊印刷页码可能不同（界面和导出统一标注「PDF 第 N 页（物理页码）」）；页面文本抽取可能保留页眉页脚或断行，因此摘录时仍需人工核对原文；来源文件变化后旧证据不能继续回查，必须重新确认来源并重新取证。
