# ResearchMate

ResearchMate 是一个面向学生文献综述写作的本地应用：在一个任务里完成「检索或导入论文 → 保存可回查的原文摘录 → 用 AI 或手写起草段落 → 逐句对照原文并确认 → 导出带证据附录的 Word」。本仓库是系统分析与设计课程 Assignment 3 的四人整合版，四个模块已合并到 `main`。应用只在本机运行，未部署到公网。

## 当前状态（2026-12-20，`main` @ `5a29575`）

- **四个工作区**：任务管理、文献与摘录、写作、模型设置。每个任务是一份保存在本地 SQLite 的独立快照，PDF 副本保存在 `data/uploads/`。
- **两种任务模式**：
  - 模拟模式：无需密钥，使用预写样例、本地 PDF 回查和手写观点，不调用模型，适合离线彩排和课堂演示。
  - 真实模式：支持同济大学 AGI、阿里云百炼（Qwen）与自定义 OpenAI 兼容接口；整篇大意和测试连接保留发送前确认；AI 写作及搜索以点击操作按钮为本次授权。
- **外发控制**：写作、修改段落、补生成英文、整篇大意和 AI 搜索词扩展都经过同一套单次授权（`review/consent.py`）。切到 AI 并点击「搜索」只授权发送本次搜索词和检索指令，不再弹确认。拒绝或撤销后请求不会发出；超时或失败不自动重试。
- **逐句核对**：每条中英文观点都要关联具体摘录并标注原文支持程度（未核对 / 完全支持 / 部分支持 / 无支持）。只有全部观点为「完全支持」、每条引用都关联到观点，且跨篇比较覆盖所选全部论文时，段落才能确认；修改正文、核对记录或来源会使已有确认失效。
- **导出**：可下载单段 Word 与 BibTeX；整篇导出包含正文、APA 7 文内引用与参考文献、BibTeX 和「证据附录」（P##.## 观点、E## 摘录、支持程度、原文、来源页码与双向回查）。
- **本机密钥保护**：在「模型设置」保存的配置在 Windows 下用 DPAPI 加密，并限制为当前 Windows 用户访问；页面保存的设置优先于环境变量与 `.env`。
- **验证**：2026-12-20 在 Windows 本机执行 `.\.venv\Scripts\python.exe -m pytest -q tests`（三篇演示 PDF 已校验），结果为 **118 passed, 95 subtests passed**（96.63 s）。

## 成员与模块

| 成员 | 负责模块 | 个人记录 |
|---|---|---|
| 龚滢蓉（A） | 系统框架、任务与 SQLite 持久化、整合与发布 | [docs/A_core.md](docs/A_core.md) |
| 王佳仪（B） | 文献检索、PDF 按页阅读、摘录/批注与证据、摘录库 | [docs/B_literature.md](docs/B_literature.md) |
| 韩钰（C） | 写作页、提示词与模型接入、生成结果校验 | [docs/C_generation.md](docs/C_generation.md) |
| 王思淼（D） | 外发授权、逐句核对与审核、引用与 Word/BibTeX 导出 | [docs/D_review.md](docs/D_review.md) |

接口与协作约定见 [docs/README.md](docs/README.md)。

## 仓库结构

```text
ResearchMate/
├── app.py                        # 入口：任务选择与四个工作区导航
├── workspace.html                # 全局界面样式
├── requirements.txt
├── .env.example                  # 环境变量示例
├── .streamlit/config.toml
├── core/                         # 任务、持久化、核对规则、模型设置
│   ├── page.py / task_manager.py / database.py / models.py / validation.py / navigation.py
│   ├── claims.py                 # 逐句核对与跨篇覆盖规则
│   ├── config.py / model_settings.py / windows_settings.py / settings_page.py
│   └── rehearsal.py / rehearsal_ui.py
├── literature/                   # 文献检索、PDF 阅读、摘录与证据
│   ├── page.py / library.py / openalex.py / crossref.py / identifiers.py
│   ├── pdf_parser.py / evidence.py / annotations.py
│   ├── reading.py / reading_ui.py / notes_ui.py
│   └── reader.html / selection.js / workspace.css
├── generation/                   # 写作、提示词与模型接入
│   ├── page.py / live_ui.py / demo.py
│   ├── prompts.py / qwen_client.py / live.py / consent.py
│   └── summary.py / synthesis.py
├── review/                       # 外发授权、逐句核对、审批、引用与导出
│   ├── consent.py / approval.py / check_ui.py
│   └── trace.py / citation.py / exporter.py / page.py
├── tests/                        # 118 项测试 + 95 个子测试
│   ├── conftest.py
│   ├── test_contracts.py / test_core.py / test_literature.py
│   ├── test_generation.py / test_generation_live.py
│   └── test_review.py / test_evidence_chain.py / test_integration.py
├── docs/                         # 模块交接记录与接口约定
│   ├── A_core.md / B_literature.md / C_generation.md / D_review.md
│   └── README.md
├── samples/                      # 合成样例、模拟样稿与三篇演示论文配置
│   ├── demo.json / video-physics-mock.json / video-physics-evidence.json
│   └── papers/video-physics/     # fetch_papers.py、video-physics-evidence.json（PDF 不提交）
└── data/                         # 本地运行数据（不提交）
    ├── uploads/.gitkeep          # 导入的 PDF 副本
    └── exports/.gitkeep          # 用量记录等本地导出
```

## 快速开始

在 Windows PowerShell 中切到仓库根目录，使用 Python 3.12 或更新版本；本次实测 Python 3.14.4、Streamlit 1.68.0、PyMuPDF 2.3、python-docx 1.2.0。初次使用执行全部命令，之后只需最后一行。

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe .\samples\papers\video-physics\fetch_papers.py
.\.venv\Scripts\python.exe -m streamlit run app.py
```

浏览器打开 [本机应用](http://127.0.0.1:8501)。第三条命令下载三篇定版演示 PDF 到 `samples/papers/video-physics/`，逐篇校验 SHA-256，已就绪的文件会跳过；校验失败会报错。可跳过该命令并手动导入任意 PDF，但依赖演示 PDF 的测试会跳过。默认只监听本机回环地址。

运行测试：

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests
```

三篇演示 PDF 就绪时为 118 passed、95 subtests passed；缺少演示 PDF 时相关测试跳过；非 Windows 系统会跳过 Windows DPAPI 测试。真实模型相关测试使用模拟 HTTP 响应，不联网、不需要密钥、不产生费用。

**重置与迁移**：在「任务管理」里打开任务的「更多」→ 勾选「确认永久删除该任务」→「删除任务」，可移除单个任务；或停止程序后删除 `data/researchmate.sqlite3`、`data/uploads/` 和 `data/exports/`（需要保留密钥时保留 `data/model-settings.json`）。迁移电脑前先停止程序，同时复制 `data/researchmate.sqlite3`、`data/uploads/` 和 `samples/papers/video-physics/` 下的演示 PDF；只复制数据库无法恢复原文。`data/model-settings.json` 受 Windows 账户保护，换电脑或 Windows 账户后需在「模型设置」重新填写密钥。

## 使用流程

### 模拟模式（无需密钥）

1. **准备任务**：「任务管理」→「新建任务」→ 任务名称、任务模式选「模拟」→「创建并打开」。空任务行会出现「载入三篇论文和原文证据」，点击后从三篇演示 PDF 建立来源和 3 条证据（需要先执行 `fetch_papers.py`）。也可在「新建任务」弹层内的「课堂彩排」中点击「新建空白任务」「打开单篇合成样例」或「新建三篇完整样例」；完整样例预置一段模拟综述、逐句核对记录和模拟批准，用于演示重开恢复。
2. **查看与摘录**：侧栏「文献与摘录」有「文献库」「摘录库」两个页签；在「文献库」的「任务文献」点击「打开」进入「PDF 阅读」。阅读工具包括「原句摘录」「整篇大意」「找原句」：选择或粘贴原文后点「保存证据」加入证据库（「画线并保存批注」只保存批注，不进入证据库）；同一论文、版本、页中内容相同的摘录只保存一次。点击「用证据写作」可跳到写作页。
3. **模拟生成或手写**：侧栏「写作」在模拟任务下有「写作」「审核」两个阶段。在「写作」选择写作类型「跨篇综述」或「单篇摘要」、勾选至少两篇论文的摘录，展开「完整请求预览」查看模型 `mock`、地址 `local://mock` 和完整指令，点「模拟生成」得到待审核草稿；也可在「手写综述观点」中填写并「保存为待审核观点」。右侧「写作草稿」可修改观点并「保存修改」。
4. **逐句核对与审核**：点击写作页底部「审核与导出」或切到「审核」阶段。在「审核与导出」中，对每条综述在「逐条核对原文」面板逐句选择「支撑这条观点的摘录」和「原文支持程度」，可先「保存核对进度」。全部观点为「完全支持」、每条引用都分到观点且满足跨篇覆盖后，「批准此条」才可用；正文有改动时按钮变为「保存修改并重新审核」。全部通过后点击「批准本次导出」→「下载 Word 彩排稿」。模拟导出使用简式编号引用，只包含已批准的综述，不包含单篇摘要和「拒绝此条」的内容。

模拟生成只对三篇演示证据和合成单篇样例有预写内容；其他摘录请使用「手写综述观点」。模拟任务不会向模型发送任何内容。

### 真实模式（需要模型配置）

1. **配置模型**：侧栏「模型设置」选择服务商：
   - 同济大学 AGI：默认模型 ID `DeepSeek-V4.1-Flash`，地址 `https://agi.tongji.edu.cn/v1/chat/completions`。
   - 阿里云百炼（Qwen）：默认模型 ID `qwen-plus`；可填「北京业务空间 ID」（只填 ID，不粘贴网址）。
   - 自定义 OpenAI 兼容接口：填写「API Base URL」（必须 HTTPS；本机 `localhost`、`127.0.0.1`、`::1` 可用 HTTP），程序会补全 `/chat/completions`。

   填写模型 ID 与 API Key 后点「保存设置」（API Key 输入框留空表示沿用已保存密钥）；「清除密钥」只清除当前服务商的密钥。「测试连接」会先显示测试消息 `Reply OK.`（`max_tokens: 32`）和完整请求体，点「仅同意本次发送」后才发送；测试不包含任务或论文内容，但可能产生少量用量。配置保存在 `data/model-settings.json`：Windows 下为 DPAPI 加密并限制当前用户访问，其他系统为 0600 权限的 JSON。也可用环境变量或 `.env` 配置（见[配置变量](#配置变量)）；「模型设置」保存的值优先。
2. **新建真实任务**：「任务管理」→「新建任务」→ 任务模式「真实」→「创建并打开」。已有模拟任务不会自动变成真实任务。
3. **导入论文与保存证据**：「文献与摘录」→「文献库」→「导入论文」上传本地 PDF（程序会从 PDF 属性和首页预填书目线索；可点「核对 DOI」向 Crossref 核对，再「采用 Crossref 书目」预填），点「导入 PDF」保存。也可以在「检索论文」中用 OpenAlex 搜索，切换结果预览摘要。有「开放 PDF」标记时可点「获取 PDF 并加入文献库」或「仅保存书目」。已收录且缺少文件的论文可在检索结果中点「一键获取 PDF」。没有直链时可点「加入文献库」，再附加本地 PDF。导入或替换 PDF、修改书目都会递增来源版本，旧证据会标记为旧版。打开 PDF 后按上文保存证据；「整篇大意」可手写，也可在预览并同意后「生成整篇大意」（会发送该 PDF 全部可提取文字，单独保存，不作为原文引证）；「找原句」默认使用本地关键字搜索；切到 AI 并点击搜索仅发送本次搜索词和检索指令。
4. **写作**：真实任务的「写作」页有「编辑与确认」「整篇导出」两个阶段。在「编辑与确认」右侧选择「历史草稿」与「撰写方式」：
   - 「AI 写」：填写「这次想写什么？」（「新建对话」可开始新段落），在左侧「查找证据」搜索并「加入本段引用」（可「定位原文」或「查看摘要」），按需勾选「跨篇比较（覆盖全部所选论文）」与「附加相关背景」（背景只用于理解，不可引用，也不来自全文）。点击「生成草稿」即发起一次请求；修改段落、补生成英文同理。应用不为这些写作请求另设输出上限，实际受模型服务限制。也可切换至「自己写」。
   - 「自己写」：在左侧加入引用，填写「段落正文」，点「保存为待审核段落」。
5. **确认段落**：生成或手写后进入「当前段落」编辑区，可改中文、English，或对 AI 草稿使用「修改要求」→「预览修改请求」（可在同一段上应用修改，保留原段 ID 并递增版本）、「补生成英文」。「保存修改」会递增版本、重置为待确认并清除相关核对与批准；修改引用同样需要保存。下方「逐条核对原文」要求为每句选择「支撑这条观点的摘录」并标注「原文支持程度」，可「保存核对进度」；全部满足后点「确认这段」，或点「不采用本段」（保留在历史中，不进入整篇正文）。面板提示「数值和单位」「否定和方向」「比较对象和基线」「实验条件和适用范围」只用于提醒，判断仍由人完成。可随时「下载本段 Word」或「下载本段参考文献 .bib」，文件会标明「未审核草稿」或「单段已确认」。
6. **整篇导出**：切到「整篇导出」。页面标题为「导出 Word」，展开「查看本次正文」可核对正文、参考文献与证据附录预览；有待确认段落时点「回到待确认段落」。全部正文段落已确认后点「确认本次正文」→「下载 Word」或「下载整篇参考文献 .bib」。整篇 Word 使用 APA 7 文内引用与参考文献、包含 BibTeX 章节，并在末尾附「证据附录」（观点与依据、原文摘录、P/E 编号、支持程度、来源版本、页码与回指）。正文、来源或文件名变化会使确认失效，需要重新核对确认。导出前和生成文件过程中都会复核最新快照与批准。

**外发与用量**：每次预览生成新的请求编号；拒绝、撤销或已使用的请求不能复用。发送时后端用当前任务、完整指令、模型、地址、参数、来源版本和提交的实际请求体再次核对指纹，在一次 SQLite 写事务中消费许可后才发起 HTTP 调用；超时或失败不会自动重试，可能已经计费，请先检查服务商用量记录。授权记录可在「任务管理」→ 任务的「更多」→「外发授权记录」查看；写作页的「未完成的历史请求」可撤销遗留的待确认或许可。每次真实调用后在 `data/exports/usage-<请求编号>.json` 记录模型、用途、耗时、输入/输出 Token 与估算费用，不含密钥、提示词或响应正文。只有 `qwen-plus` 且输入 Token 不超过 128000 时才按每百万输入 0.8 元、输出 2 元估算费用（不抵扣缓存和免费额度），其余不估算，实际金额以服务商账单为准。

## 配置变量

`core/config.py` 支持以下变量，可在进程环境或项目根目录 `.env` 中设置；当前 `.env.example` 只列出常用项，其余可直接添加到 `.env`。`模型设置` 保存的本地配置会覆盖同名环境变量和 `.env`。

| 变量 | 用途 |
|---|---|
| `LLM_PROVIDER` | 服务商：`qwen`（默认）、`tongji` 或 `custom` |
| `TONGJI_API_KEY`、`TONGJI_MODEL` | 同济大学 AGI 密钥与模型 ID |
| `QWEN_API_KEY`、`QWEN_MODEL`、`QWEN_WORKSPACE_ID` | 阿里云百炼密钥、模型 ID、可选北京业务空间 ID |
| `CUSTOM_API_KEY`、`CUSTOM_MODEL`、`CUSTOM_API_URL` | 自定义 OpenAI 兼容接口密钥、模型 ID、API Base URL |
| `OPENALEX_API_KEY` | 可选的 OpenAlex 额度密钥；不填时匿名检索 |

不要在示例、截图、测试或提交中写入密钥。`.gitignore` 已排除 `.env`、`data/` 下的运行数据与演示 PDF 等。

## 测试与验证记录

- 2026-12-20，`main` @ `5a29575`：`pytest -q tests` 为 118 passed、95 subtests passed（96.63 s）。三篇演示 PDF 已由 `fetch_papers.py` 下载并通过 SHA-256 校验；证据分别可在第 2、13、1 页回查（3/3）。
- 测试覆盖：SQLite 事务与跨进程恢复、三篇 PDF 的按页证据与回查、模拟与真实生成解析、五个授权状态的单次消费与并发、DPAPI 设置读写、逐句核对与跨篇覆盖、审批失效、单段与整篇 Word/BibTeX 导出、证据附录与双向回查，以及 Streamlit AppTest 页面流程。真实 HTTP 均以桩替代。
- 模块实验记录与展示文稿：[A 框架与恢复](docs/A_core.md) · [B 文献与证据](docs/B_literature.md) · [C 生成与实测](docs/C_generation.md) · [D 授权、审核与导出](docs/D_review.md)。
- D 于 2026-12-19 用本机三篇多模态空间智能论文完成过一次浏览器完整流程（上传 PDF、取证、手写综述、审核、修改拦截、重新批准、Word 打开），原始材料保存在组内共享位置，不随仓库提交；该记录早于 2026-12-20 合并的逐句核对与证据附录改动，当前版本流程以自动化测试为准，展示前需按当前 `main` 再走查一次浏览器流程。

## 说明与限制

- 单机单用户原型：只监听本机回环地址，没有账号、多用户协作、云部署或后台任务队列；真实模型调用同步等待，超时上限为连接 8 秒、读取 60 秒。
- 逐句核对中的提醒是规则匹配，不能替代人工判断；证据原文本身可能被误读，引用覆盖也只保证每篇指定论文被引用、每条引用被分配，不保证语义一定正确。
- 模拟生成仅能复现演示证据和合成单篇样例的预写内容；其他内容需手写。真实模型输出经过 JSON 结构、请求编号、任务归属、证据 ID 和版本校验，但其内容质量仍取决于模型和所选证据。
- 导出为可编辑 `.docx` 和 `.bib`；参考文献字段缺失时不会编造，但排版、BibTeX 条目类型推断和 CSL 细节仍需在 Word 中人工核对；最终提交前请在展示电脑上实际打开检查。
- PDF 仅支持带文本层的文件；扫描件会提示无文本层。证据回查绑定 PDF 物理页与文件指纹，文件变动会使来源失效并要求重新确认。
- 迁移任务数据时必须同时复制 `data/uploads/` 与演示 PDF；`data/model-settings.json` 受 Windows 账户保护，不能跨账户或跨电脑解密，需要重新填写密钥。
- 展示 PPT、备用视频和部分个人材料由组员在组内共享位置交付，不在本仓库中；仓库只包含源码、测试、样例与文档。
