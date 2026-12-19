# B ｜文献检索、PDF 阅读、证据提取

**你负责从找到论文到保存可回查的原文。C 用你的证据生成内容，D 用你的数据核对引用。**

- [x] **交付文献检索和导入页面。** 用 OpenAlex 搜索并选择论文，用 Crossref 核对 DOI 元数据。检索失败时允许手动录入并上传本地 PDF。
- [x] **交付 PDF 阅读和证据选择功能。** 用 PyMuPDF 按页提取文字，允许用户选取、保存和回看原文。没有文本层时给出提示。
- [x] **交给 C、D 一套演示材料。** 三篇定版原文获取方式和每篇一条可回查证据已备齐。证据包含论文 ID、版本、作者、年份、题名、DOI、证据 ID、PDF 页码和原文。可从 `E-VIDPHYS-01` 开始联调。
- [ ] **交给 A 定位测试记录和展示页。** 逐条对照 PDF，记录正确定位条数、总条数和失败原因，说明选用按页提取的理由与局限。

**验收**　从任意一条已保存证据都能回到正确论文和页码，找到相同原文。断网后仍能导入本地 PDF 并保存证据。

**上台讲 2.5 分钟**　演示搜索、导入、摘取原文和页码回查，展示定位结果。

## 本模块接口

页面入口为 `render(task_id: str) -> None`。请使用 [共享模型](../core/models.py)，按 [接口约定](README.md) 实现以下函数。

- [literature/openalex.py](../literature/openalex.py)　`search_papers`
- [literature/crossref.py](../literature/crossref.py)　`lookup_doi`
- [literature/pdf_parser.py](../literature/pdf_parser.py)　`extract_pages`、`import_paper`、`replace_paper`
- [literature/evidence.py](../literature/evidence.py)　`create_evidence`、`create_abstract_evidence`、`resolve_evidence`

## 开发与交接

- 模块 [literature](../literature/)，入口 `page.py`，分支建议 `feature/literature`
- 测试 [test_literature.py](../tests/test_literature.py) · [接口约定](README.md) · [全组分工](../README.md)

| 场景 | 操作与输入 | 预期 | 实测与证据 | 状态 |
|---|---|---|---|---|
| 三篇真实论文的证据回查 | 以本页记录的 PDF 版本和页码创建并回查证据 | 指纹匹配，原文在同一物理页可见 | 3/3 条通过。分别核对第 2、13、1 页的文字和版面 | 后端通过 |
| 页码与文本层 | 用三页测试文件，其中第二页空白；另用无文本 PDF | 保留物理页号，错页、页码 0 和无文本文件给出提示 | 模块测试通过 | 后端通过 |
| 来源变化与任务归属 | 改动已登记 PDF、提升来源版本，或从另一任务请求证据 | 拒绝失效或跨任务证据 | 模块测试通过 | 后端通过 |
| 真实在线检索与核对 | 匿名搜索 `Synthesizing scientific literature with retrieval-augmented language models`，将同名结果加入文献库后核对 DOI | 显示真实候选，加入任务，并呈现可确认的书目 | OpenAlex 返回 10 条，选中同名记录并加入。Crossref 返回 `10.1038/s41586-025-10072-4` 的书目，页面显示采用按钮 | 真实 API 与 AppTest 通过 |
| 检索失败与本地导入 | 模拟 OpenAlex 无法连接，继续上传带文本层的 PDF，摘录和回查 | 搜索错误与本地功能各自处理 | 上传、保存和回查通过 | 模拟网络故障通过 |
| 本地页面导入与回查 | 从文献页上传 PhysQ2QBench，用图 2 同页原文创建证据，切到第 1 页再点击回查 | 能返回第 2 页，显示该页图像及保存的原文 | Streamlit AppTest 通过，整条路径使用本地 PDF | 会话联调通过 |
| 本地重开任务 | A 接入 SQLite 后，由独立进程打开三篇演示论文任务 | 论文和证据可以恢复并回查 | [A 联调记录](A_core.md) 中 3 条摘录均能定位，另有双会话上传和审核测试 | 本地通过，现场断网待测 |

## 演示题目与 C、D 交接

**AI 生成视频的物理一致性评测方法比较**

比较三篇论文使用的评测证据，包括对照规则判断、从视频量测物理量，以及对照仿真轨迹。三篇使用各自的任务、模型和评分体系，综述比较它们能发现的错误以及各自的测量条件。

| 证据 ID | 论文与锁定版本 | PDF 物理页 | 可支撑的内容 | 本地文件名 |
|---|---|---:|---|---|
| `E-VIDPHYS-01` | Cui 等，PhysQ2QBench，2026 年 arXiv v1 | 2 | 自由落体示例从释放时刻计时，检验下落位移随时间平方变化。课堂优先展示同页图 2 | `physq2qbench-cui-2611.40807v1.pdf` |
| `E-VIDPHYS-02` | Gu 等，PhyWorldBench，ICLR 2026，arXiv v3 | 13 | 分别用提示词与画面匹配、动作与物理规律匹配来评估视频 | `phyworldbench-gu-2507.13428v3.pdf` |
| `E-VIDPHYS-03` | Su 等，VidPhysOracle，2026 年 arXiv v1 | 1 | 将生成结果与物理仿真产生的参考轨迹对比 | `vidphysoracle-su-2612.11319v1.pdf` |

- 在仓库根目录运行 `.\.venv\Scripts\python.exe .\samples\papers\video-physics\fetch_papers.py`，脚本会从 arXiv 获取三篇定版 PDF、校验指纹并存入 `samples/papers/video-physics/`。已就绪的文件会跳过。也可从版本链接下载并按上表命名。[PhysQ2QBench PDF](https://arxiv.org/pdf/2611.40807v1) · [PhyWorldBench PDF](https://arxiv.org/pdf/2507.13428v3) · [VidPhysOracle PDF](https://arxiv.org/pdf/2612.11319v1)
- [交接样例](../samples/papers/video-physics/video-physics-evidence.json) 随仓库提供，可按共享 `Task`、`Paper`、`Evidence` 结构读取。三条记录使用真实原文，`mode: mock` 用于开发联调，样例草稿列表为空。原文由组员从 arXiv 下载到本机。[arXiv 转载说明](https://info.arxiv.org/help/license/reuse.html)
- 页码从 PDF 文件的第一页起算，保存原文和来源指纹。回查时先验证指纹，再从同一份 PDF 字节读取指定页。若文件改变，需要重新确认来源。原文匹配允许页面换行和空白差异，保存用户选择的文本。
- 本地启动用 `.\.venv\Scripts\python.exe -m streamlit run app.py`，侧栏进入「文献与证据」。在「文献库」导入 PDF 后点「打开」，也可在空白会话载入本机的三篇演示论文。「证据阅读」左侧显示原页，右侧选取并保存原文。双栏下方直接展示全部不同的摘录，每条可独立回到对应页。同一论文、版本和页中的相同原文仅保存一次，空格和换行差异不影响判断。布局和配色沿用第一次作业 UI-02、UI-03 的原型。
- 文献库桌面左侧可搜索并加入文献，右侧可导入新 PDF 或管理选中的文献。上传新 PDF 时在本地读取可用的文档属性和首页书目线索。点击「核对 DOI」后显示 Crossref 返回的书目，点击「采用 Crossref 书目」后预填表单，再保存变更。修改书目或附加、替换 PDF 会递增版本，旧版摘录在证据列表中标识为旧版。
- OpenAlex 基础检索可匿名使用。需要自己的请求额度时，在项目根目录的 `.env` 填 `OPENALEX_API_KEY`，也可以设置同名环境变量。[OpenAlex 认证说明](https://help.openalex.org/api/authentication/)
- 模块复测用 `.\.venv\Scripts\python.exe -m pytest -q tests`。本分支通过 SQLite 保存，空白任务在「任务管理」页点击「载入三篇论文和原文证据」。
