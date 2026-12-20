# 开发协作与接口约定

[全组分工](../README.md) · [A 任务管理](A_core.md) · [B 文献](B_literature.md) · [C 生成](C_generation.md) · [D 审核](D_review.md)

**当前状态（2026-12-20，`main` @ `5a29575`）**　四个模块已合并到 `main`，全部接口函数均已实现，`pytest -q tests` 为 118 passed、95 subtests passed。从共同的 `main` 创建功能分支；每人维护自己的模块、测试和个人记录，公共入口、依赖和数据结构由 A 统一合并。

## 入口与公共约定

`app.py` 的 `main() -> None` 建立当前任务并提供四个工作区，分别调用：`core.page.render`（任务管理）、`literature.page.render`（文献与摘录）、`generation.page.render`（写作）、`core.settings_page.render`（模型设置）。`generation.page.render` 在模拟任务显示「写作 / 审核」阶段（审核由 `core.rehearsal_ui.review` 渲染），在真实任务显示「编辑与确认 / 整篇导出」阶段（整篇导出直接调用 `review.page.render`）。因此没有独立的顶层审核导航，旧页面名由 `core.navigation.navigate` 做兼容跳转。

各模块页面按 `database.load_task(task_id)` 读取当前任务快照，改动后通过 `save_task`、`update_task` 或任务管理接口保存；页面不得缓存旧快照后直接覆盖。公共 [demo.json](../samples/demo.json) 只读，使用任务管理页复制样例时重新分配 ID。旧会话预览的兼容分支仍保留在文献页中，但当前 SQLite 入口不会触发；没有会抛出 `NotImplementedError` 的占位函数。

| 提供方 → 使用方 | 约定 |
|---|---|
| A → 全员 | `task_id` 标识任务，各模块只访问当前任务的记录；持久化与版本比较由 `core.database` 和 `core.validation` 负责，保存后可恢复 |
| B → C、D | `papers` 保存来源与版本，`evidence` 用 `paper_id` 和 `paper_version` 关联来源；PDF 页码从 1 开始且为物理页，`text` 保留原文；来源变化时递增 `Paper.version`，旧证据保留但标为旧版 |
| C → D | C 构造 `GenerationRequest`（模型、提示词、证据、参数、用途与可选草稿版本）并生成预览；真实请求只能引用当前有效且被选择的证据；解析输出后写入 `Draft`，初始为 `pending` |
| D → C、A | D 提供 `review.consent` 单次授权与 `review.approval` 核对/审批。发送方必须在 `live.send` 中先通过 `consent.consume_for_send` 消费许可再联网；核对或批准要求逐句满足 `core.claims` 规则 |
| D → A | 审批绑定草稿版本、核对记录、观点正文、证据与来源版本（含 PDF 指纹）；正文、核对或来源变化后失效并重新批准 |
| 全组 → A | 每次合并附运行步骤、测试结果和未完成项；录屏时隐藏密钥 |

- **ID 与记录**：ID 为非空字符串，由创建方生成且不可复用；`used_ids` 记录曾分配的 ID。每条记录只属于一个任务。外部元数据用 `Metadata`，加入任务后用 `Paper`。作者按原始顺序用分号分隔，未知年份为 `None`。生产代码不要用页面展示顺序当 ID。
- **Task 与不可变记录**：`Task` 是整份任务快照（`papers`、`evidence`、`drafts`、`consents`、`approvals`、`overviews` 与 `revision`）。其余记录为不可变数据类，更新时用 `replace` 生成新对象。JSON 中的 `evidence_ids` / `required_papers` / `checks` 转为 tuple。原文证据不可原地修改，更新时生成新 ID。修改书目或替换 PDF 时递增 `Paper.version`。修改观点时递增 `Draft.version`。
- **本地辅助数据**：批注、摘录/证据备注、写作对话上下文存放在 SQLite 独立表（`paper_annotations`、`evidence_notes`、`writing_context`），不属于任务溯源快照，不进入外发授权指纹或导出正文；`overviews`（整篇大意）属于 Task，但不算原文证据，不进入正文引用。
- **保存与版本**：调用方把新记录加入 Task，或接收返回的新 Task，再通过 `save_task` 保存。新任务 `revision` 为 0，保存后使用返回的递增版本。保存时拒绝跨任务引用、过期版本和非法状态转移。授权函数自行持久化，调用后要重新读取任务，禁止用旧快照恢复已消费许可。
- **证据与生成**：C 的请求只能引用 `validate_checks` 所依据的当前有效证据。`summary` 必须恰好返回一条观点；`synthesis` 至少引用两篇论文（未填 `writing_intent`、非 `【跨篇比较】` 的旧模拟路径），真实意图写作允许单篇段落。`build_request` 在跨篇比较时记录 `required_papers`（全部所选论文），解析与审批阶段都要求覆盖。真实模型改写段落须保留原段的 `required_papers`。
- **授权状态**：只允许 `pending → allowed / denied`、`pending / allowed → revoked`、`allowed → consumed`；`request_id` 不可复用。`preview_request` 记录指纹，`decide_consent` 须匹配预览，`consume_for_send` 连同实际 HTTP 请求体、来源版本和 PDF 文件指纹再核验，`record_outcome` 只能在 `consumed + unknown` 时更新为 `received` / `failed`。校验和消费必须在同一次数据库写事务中完成，网络等待发生在提交后。
- **核对与审批**：每条中英文观点都要关联至少一条摘录并标注支持程度（`pending` / `full` / `partial` / `none`）；批准要求全部为 `full`、每条引用都分配到观点、跨篇比较覆盖 `required_papers`。批准记录绑定正文、版本、核对、证据、来源版本与文件指纹；修改正文、引用或核对记录会清空相关确认。最终批准绑定任务名称和纳入正文的逐段批准顺序。
- **导出范围**：只导出 `kind == "synthesis"` 且未 `rejected` 的正文；单篇摘要和 `rejected` 段落不进入整篇正文；空正文或存在 `pending` 正文时阻止导出。`export_docx` 在 SQLite 写锁内复核最新快照与最终批准；导出期间任务变化则拒绝覆盖。模拟任务的彩排稿只允许 `mock` 任务且经由同一批准规则。
- **异常约定**：`KeyError` 表示记录不存在，`ValueError` 表示输入或引用不合法，`PermissionError` 表示未获授权或批准，`RuntimeError` 表示版本冲突或服务/文件失败。页面需要提示用户，避免泄露密钥。
- **配置与密钥**：`load_settings` 先读进程环境与 `.env`，再由 `data/model-settings.json` 覆盖；Windows 下该文件由 DPAPI 加密并限制为当前用户访问，其他系统为 0600 JSON。禁止把密钥写入示例、截图、测试、文档或提交。

## 可运行的本地读写示例

在仓库根目录运行。此例只写一个新的模拟任务，使用合成摘要作为证据，不依赖网络或 PDF。示例直接写入核对结果来演示接口；真实页面必须由用户逐句选择支持程度并获取操作决定，不能把模拟核对当作人工审核。

```python
from dataclasses import replace
from core import database as db, task_manager as tm, rehearsal, claims
from core.models import Metadata
from literature import evidence, pdf_parser

db.init_db()
task = tm.create_task("读写联调")
paper = pdf_parser.import_paper(task, Metadata("Demo Study", "Chen, L.", 2026))
task.papers.append(paper)
task = db.save_task(task)

text = "The sample included 30 students."
item = evidence.create_abstract_evidence(task, paper.paper_id, text, text)
task.evidence.append(item)
task = db.save_task(task)

task = rehearsal.add_claim(task, "样例纳入 30 名学生。", (item.evidence_id,))
draft = task.drafts[-1]
points = [replace(c, support="full") for c in claims.split_checks(draft)]
task = db.save_task(claims.assign_checks(task, draft.draft_id, points))
task = rehearsal.review_claim(task, draft.draft_id, draft.claim, approve=True)
task = rehearsal.approve_export(task)
saved = tm.open_task(task.task_id)
assert saved == task
assert saved.papers[0].paper_id == saved.evidence[0].paper_id
assert saved.evidence[0].evidence_id in saved.drafts[0].evidence_ids
assert saved.approvals[0].draft_version == saved.drafts[0].version
assert saved.approvals[-1].draft_id is None
```

**D 的事务接口**　使用 `db.update_task(task_id, change)`。回调收到最新快照，须在回调中核对请求、来源和许可，返回更新后的 Task；抛出异常时整笔回滚。回调内不嵌套数据库写入、不联网，提交返回后才能发起网络请求。[双线程示例](../tests/test_core.py) 验证同一授权只有一个消费者成功。数据库检查状态转移和记录归属，业务指纹计算和请求核验由 D 的 `review/consent.py` 负责。

已有来源升级时历史证据保留，受影响的已批准观点退回 `pending` 并清空核对，其他观点的批准保留。旧快照写入抛出 `RuntimeError`。刷新后须重新确认修改内容，不能只改 revision 重试。

## 正式模块交接调用示例

以下为接口实现后的调用顺序。假设已有本地 PDF，且用户已选择原文或生成跨篇草稿。真实调用时必须在界面获取用户决定；示例中的变量由页面传入，`user_allowed` 等不是自动为真。

```python
from dataclasses import replace
from pathlib import Path

from core import database as db, task_manager, claims
from literature import pdf_parser, evidence
from generation import prompts, live, synthesis
from review import consent, approval, exporter

db.init_db()
task = task_manager.create_task(name, mode="live")
paper = pdf_parser.import_paper(task, metadata, pdf_path)
task.papers.append(paper)
task = db.save_task(task)
item = evidence.create_evidence(task, paper.paper_id, page, selected_text)
task.evidence.append(item)
task = db.save_task(task)
# 重复上面的导入和取证步骤，用户选好跨篇证据后再构造请求。

model, endpoint = live.configuration()
request = prompts.build_request(task, "synthesis", selected_ids, model=model, endpoint=endpoint)
consent.preview_request(request)          # 页面展示 live.payload(request)
decision = consent.decide_consent(request, allow=user_allowed)  # 须匹配预览
if decision.status == "allowed":
    result = live.send(request)           # 内部 consume_for_send(request, body) 后才 POST
    task = db.load_task(task.task_id)
    task.drafts.extend(synthesis.parse_synthesis(task, request, result))
    task = db.save_task(task)

# 逐句核对与逐条审批，每次只处理用户当前选中的一条。
task = db.load_task(task.task_id)
draft_id = task.drafts[-1].draft_id
draft = next(d for d in task.drafts if d.draft_id == draft_id)
checks = [replace(c, support="full") for c in claims.split_checks(draft)]
# 上面为示例简写：真实页面由 check_ui 逐句采集摘录与支持程度，并调用 assign_checks。
task = db.save_task(claims.assign_checks(task, draft_id, checks))
task = db.save_task(approval.review_draft(task, draft_id, approve=user_approved))

# 全部正文段落已确认后，再由用户点击最终批准并导出。
if user_confirmed_export:
    task = db.save_task(approval.approve_export(task))
    destination = Path("data/exports/ResearchMate.docx")
    exporter.export_docx(task.task_id, destination)
```

界面中的实际流程使用 `generation/live_ui.py` 的 `request_panel` / `writing_request` 复用上述授权顺序：开始预览时调用 `preview_request`，点击「仅同意本次发送」或「拒绝发送」时调用 `decide_consent`，随后由 `live.send` 用实际请求体调用 `consume_for_send`。`consume_consent(request)` 保留为使用默认 `payload(request)` 的等价入口；`generation.consent` 只是转发到 `review.consent` 的兼容模块。

## 函数清单

下列签名与对应 Python 文件一致。调整接口时同步更新本页和调用方。`tests/test_contracts.py` 会核对带返回类型标注的公开函数，因此每节只列同一模块中带完整标注的函数；未标注返回类型的辅助函数在文末用粗体名称列出。

### [core/config.py](../core/config.py)

- `load_settings() -> dict[str, str]`　读取进程环境、`.env` 与页面保存的本地模型设置，页面设置优先；缺失项不返回。密钥仅供后端使用。

### [core/database.py](../core/database.py)

- `init_db(path: Path = DATA_DIR / "researchmate.sqlite3") -> None`　初始化本次运行使用的数据库，重复执行不清空数据。
- `list_tasks() -> list[tuple[str, str]]`　列出任务 ID 与名称。
- `decode_task(data: dict) -> Task`　把 JSON 快照转换为共享数据类（含 tuple 字段）。
- `load_task(task_id: str) -> Task`　按 ID 读取完整快照，找不到时抛出 `KeyError`。
- `evidence_notes(task_id: str | None = None) -> dict[tuple[str, str], str]`　读取本地摘录备注（不进入快照或导出）。
- `save_evidence_note(task_id: str, evidence_id: str, note: str, *, expected: str) -> None`　按旧备注乐观保存（最多 1200 字），证据不存在或备注冲突时报错。
- `source_path(relative: str) -> Path`　校验并返回托管 PDF 路径，只允许 `data/uploads/` 与 `samples/papers/` 下的本地 PDF。
- `writing_context(task_id: str, draft_id: str) -> tuple[str, list[str]]`　读取本地写作意图与修改要求上下文。
- `save_task(task: Task, *, context: tuple[str, str, list[str]] | None = None) -> Task`　按 revision 原子保存，拒绝过期写入及回滚已消费授权；可同时保存草稿的写作上下文（不进入导出）。
- `update_task(task_id: str, change: Callable[[Task], Task]) -> Task`　在单个写事务中读取并更新任务，回调禁止联网或嵌套保存。
- `delete_task(task_id: str) -> None`　只删数据库记录（页面删除用 `task_manager.remove_task`）。
- `delete_with_uploads(task_id: str) -> None`　删除任务后清理仅由该任务独占的上传副本，共享文件保留。

### [core/task_manager.py](../core/task_manager.py)

- `create_task(name: str, *, mode: Mode = "mock") -> Task`　生成任务 ID 并保存新任务。
- `open_task(task_id: str) -> Task`　打开任务并核对托管来源文件，缺失或指纹不符时抛出 `ValueError`。
- `remove_task(task_id: str, *, confirmed: bool) -> None`　仅在 `confirmed is True` 时删除任务及本任务独占文件。

### [core/claims.py](../core/claims.py)

- `split_checks(draft: Draft) -> tuple[ClaimCheck, ...]`　按中英文句子生成初始核对项；句数不一致时分别列出。

其余核对规则函数未标注返回类型：**sentences(text)** 拆分句子；**checks_for(draft)** 返回已保存核对项或初始拆分；**validate_checks(draft, complete=…)** 校验记录与正文一致、引用合法，`complete=True` 时要求每句完全支持且引用全部关联；**coverage(task, draft)** 要求跨篇比较至少两篇并覆盖全部 `required_papers`；**assign_checks(task, draft_id, checks)** 保存核对并退回 `pending`、清除该段与整篇批准；**reminders(point)** 返回四类核对提醒。

### [core/model_settings.py](../core/model_settings.py)

- `path() -> Path`　返回模型设置文件路径 `data/model-settings.json`。
- `read() -> dict[str, str]`　读取本地模型设置，支持 DPAPI 保护格式并兼容旧明文文件。
- `save(values: dict[str, str]) -> None`　过滤并保存设置；Windows 下 DPAPI 加密并限制当前用户访问，其他系统写 0600 JSON。

### [core/windows_settings.py](../core/windows_settings.py)

- `protect(data: bytes) -> str`　用 Windows DPAPI 保护字节并返回编码字符串。
- `unprotect(value: str) -> bytes`　解除 DPAPI 保护；非 Windows 或损坏数据时报错。
- `restrict_access(path: Path) -> None`　限制文件仅当前 Windows 用户可访问。

### [core/rehearsal.py](../core/rehearsal.py)

- `load_video_sources(task: Task) -> Task`　向空白模拟任务一次性载入三篇演示论文和证据，缺少 PDF 时原任务不变。
- `create_sample() -> Task`　复制公共样例并补充合成 PDF，分配新 ID。
- `suggested_claim(task: Task, refs: tuple[str, ...]) -> str`　为匹配的演示证据返回预写模拟观点。
- `add_claim(task: Task, text: str, refs: tuple[str, ...]) -> Task`　在模拟任务中创建手写或预写观点。
- `review_claim(task: Task, draft_id: str, text: str, *, approve: bool) -> Task`　模拟彩排中保存正文并按用户决定审批或拒绝。
- `body(task: Task) -> list[Draft]`　返回模拟彩排可导出的正文。
- `approve_export(task: Task) -> Task`　批准模拟任务的最终导出。
- `create_complete_sample() -> Task`　创建含三篇论文、逐句核对与模拟批准/最终批准的独立完整样例。
- `export_word(task_id: str) -> bytes`　返回可编辑的离线彩排稿 Word 字节。

### [core/validation.py](../core/validation.py)

- `record_ids(task: Task) -> set[tuple[str, str]]`　收集任务中各记录的 ID 与类型，用于全局去重。
- `validate_snapshot(task: Task, previous: Task) -> Task`　校验快照引用、版本与状态变化，拒绝跨任务或非法更新。

### [core/page.py](../core/page.py)

- `render(task_id: str) -> None`　任务管理页面：新建（模拟/真实）、打开、改名、保存名称、查看外发授权记录、确认删除与课堂彩排样例。

### [core/settings_page.py](../core/settings_page.py)

- `render(task_id: str) -> None`　模型设置页面：服务商、模型 ID、API Key、保存/清除密钥与发送前确认的测试连接。

### [core/rehearsal_ui.py](../core/rehearsal_ui.py)

- `write(task_id: str) -> None`　模拟写作兼容页面。
- `review(task_id: str) -> None`　模拟「审核」阶段页面：逐条核对、批准/拒绝、彩排稿预览与下载。

### [literature/openalex.py](../literature/openalex.py)

- `search_papers(query: str, *, limit: int = 10) -> list[Metadata]`　检索候选文献，不上传论文内容；可选 `OPENALEX_API_KEY`。

### [literature/crossref.py](../literature/crossref.py)

- `lookup_doi(doi: str) -> Metadata | None`　用 DOI 核对元数据，未找到返回 `None`。

### [literature/identifiers.py](../literature/identifiers.py)

- `normalize_doi(value: str | None) -> str | None`　规范化 DOI，供去重与核对。

### [literature/pdf_parser.py](../literature/pdf_parser.py)

- `extract_pages(path: Path) -> dict[int, str]`　按物理页码提取 PDF 文本，保留空白页，没有文本层时抛出 `ValueError`。
- `page_text(page: pymupdf.Page) -> str`　读取单页文本。
- `open_paper_pdf(paper: Paper) -> pymupdf.Document`　校验来源文件指纹后打开 PDF 供读取或渲染。
- `verify_paper_file(paper: Paper) -> None`　核对托管 PDF 存在且 SHA-256 与登记一致。
- `paper_texts(paper: Paper) -> tuple[str, ...]`　按带指纹与文件状态戳的缓存读取全部页文本；文件缺失或替换立即失效。
- `read_paper_page(paper: Paper, page: int) -> str`　校验来源后读取指定物理页文本。
- `suggest_pdf_metadata(content: bytes) -> Metadata`　从 PDF 属性和首页文本读取本地书目线索，供导入表单预填。
- `bibliographic_fields(metadata: Metadata) -> dict`　返回写入数据库用的书目字段字典。
- `import_pdf_bytes(task: Task, metadata: Metadata, content: bytes, *, uploads_dir: Path | None = None) -> Paper`　托管 PDF 字节并分配论文 ID 与指纹，返回尚未保存的论文。
- `import_paper(task: Task, metadata: Metadata, pdf: Path | None = None) -> Paper`　分配论文 ID，托管可选 PDF 并记录指纹，返回尚未保存的论文。
- `replace_paper_bytes(paper: Paper, metadata: Metadata, content: bytes | None, *, uploads_dir: Path | None = None) -> Paper`　保留 ID 并递增来源版本，提供新字节时托管替换文件。
- `replace_paper(paper: Paper, metadata: Metadata, pdf: Path | None = None) -> Paper`　保留 ID 并递增来源版本，未提供新 PDF 时保留原文件。

### [literature/evidence.py](../literature/evidence.py)

- `distinct_evidence(items: list[Evidence]) -> list[Evidence]`　按来源版本、页和规范化原文去重展示。
- `create_evidence(task: Task, paper_id: str, page: int, text: str) -> Evidence`　核对页码与原文，返回带新 ID 的 PDF 证据。
- `create_abstract_evidence(task: Task, paper_id: str, abstract: str, text: str) -> Evidence`　核对已确认的摘要原文，标记来源为 `abstract`。
- `resolve_evidence(task: Task, evidence_id: str) -> tuple[Paper, Evidence]`　核对归属、版本及可用性，返回来源与证据。
- `request_evidence(task: Task, evidence_id: str) -> tuple[Paper, Evidence]`　读取用于请求构造与指纹核对的来源和证据。

### [literature/library.py](../literature/library.py)

- `save_task(task: Task, preview: bool) -> Task`　保存文献库当前任务，预览模式下写入会话而非数据库。
- `render_library(task: Task, key: str, preview: bool, reader_view: str) -> None`　渲染检索论文、导入论文与任务文献管理面板。

### [literature/page.py](../literature/page.py)

- `excerpts(task_id: str) -> None`　渲染摘录库筛选列表与回查入口。
- `render(task_id: str) -> None`　文献与摘录页面：文献库、PDF 阅读与摘录库页签。

### [generation/prompts.py](../generation/prompts.py)

- `request_prompt(task: Task, request: GenerationRequest) -> str`　按构造请求时的选项重建提示词，供授权与响应校验共用。
- `build_request(task: Task, kind: Kind, evidence_ids: tuple[str, ...], *, model: str, endpoint: str, max_tokens: int = 2048, intent: str = "", include_context: bool = True) -> GenerationRequest`　生成新请求 ID 与完整预览；勾选的原文摘录是唯一可引用证据；`writing_intent` 或 `【跨篇比较】` 触发跨篇比较时要求至少两篇并记录 `required_papers`；真实意图写作可附带受限的不可引用背景（每篇最多 2 句、总计不超过 1800 字符）。

### [generation/qwen_client.py](../generation/qwen_client.py)

- `sample_task() -> Task`　读取三篇演示证据 JSON 为 Task。
- `generate(request: GenerationRequest) -> GenerationResult`　模拟模式按原文与来源匹配本地预写样例，真实模式转调 `live.send`。

### [generation/summary.py](../generation/summary.py)

- `parse_summary(task: Task, request: GenerationRequest, result: GenerationResult) -> Draft`　验证请求与单篇证据，生成一条待审核摘要。

未标注返回类型的 **parse_claims(task, request, result, kind)** 负责摘要/综述共用的 JSON 解析、请求编号与证据校验。

### [generation/synthesis.py](../generation/synthesis.py)

- `parse_synthesis(task: Task, request: GenerationRequest, result: GenerationResult) -> list[Draft]`　按观点解析跨篇综述，拒绝未知、未选、重复或缺失的引用，并校验跨篇 `required_papers` 覆盖。

### [generation/page.py](../generation/page.py)

- `save_changes(task: Task, edits: dict[str, str]) -> Task`　保存模拟写作草稿修改，递增版本、退回待确认并清空核对与批准。
- `render(task_id: str) -> None`　写作页面：按任务模式渲染模拟「写作 / 审核」或真实「编辑与确认 / 整篇导出」阶段。

### [review/consent.py](../review/consent.py)

- `preview_request(request: GenerationRequest) -> Consent`　保存待授权记录与请求指纹，预览显示完整请求，不发起外部调用。
- `decide_consent(request: GenerationRequest, *, allow: bool) -> Consent`　按用户决定保存 `allowed` 或 `denied`，须匹配预览。
- `revoke_consent(task_id: str, request_id: str) -> Consent`　撤销 `pending` 或 `allowed` 许可。
- `consume_consent(request: GenerationRequest) -> Consent`　使用默认请求体核验并原子消费许可。
- `consume_for_send(request: GenerationRequest, body: dict) -> Consent`　连同实际 HTTP 请求体、来源版本与 PDF 指纹核验并原子消费许可；发送路径使用此函数。
- `record_outcome(request: GenerationRequest, outcome: str) -> None`　把已消费且结果未知的记录更新为 `received` 或 `failed`。

### [review/approval.py](../review/approval.py)

- `create_manual_draft(task: Task, claim: str, evidence_ids: tuple[str, ...]) -> Draft`　创建待审核人工观点，拒绝外发时仍可使用。
- `edit_draft(task: Task, draft_id: str, claim: str, evidence_ids: tuple[str, ...]) -> Task`　更新观点与引用并递增版本，清空核对与相关批准。
- `validate_download(task: Task, draft: Draft) -> None`　待审稿允许单段下载；已确认稿必须具有当前有效批准戳。
- `review_draft(task: Task, draft_id: str, *, approve: bool) -> Task`　按用户决定批准或拒绝一条观点，记录对应版本；批准前执行完整核对与跨篇覆盖校验。
- `can_export(task: Task) -> bool`　复核最终批准、正文与来源是否仍匹配。
- `invalidate_stale(task: Task) -> Task`　清除失效的逐条与最终批准，受影响段落退回 `pending` 并清空核对，保留无关批准。
- `approve_export(task: Task) -> Task`　核对所有纳入正文的段落，记录绑定任务名称与逐段快照哈希的最终批准。

未标注返回类型的 **body(task)** 返回纳入整篇正文的未拒绝综述段落。

### [review/citation.py](../review/citation.py)

- `authors(paper: Paper) -> list[str]`　拆分并规范化作者列表。
- `format_citation(paper: Paper, *, suffix: str = "") -> str`　输出 APA 7 文内引用，`suffix` 用于同作者同年消歧。
- `reference_parts(paper: Paper, suffix: str = "") -> list[tuple[str, bool]]`　生成参考文献条目及斜体片段，缺失信息不得编造。
- `format_reference(paper: Paper, *, suffix: str = "") -> str`　生成纯文本参考文献条目。
- `citation_plan(papers: list[Paper]) -> list[tuple[Paper, str]]`　按作者、年份、题名、`paper_id` 排序并分配同作者同年 a/b/c 后缀。

### [review/exporter.py](../review/exporter.py)

- `export_draft_bib(task_id: str, draft_id: str, expected_version: int) -> bytes`　导出单段 BibTeX 字节，核对草稿版本与批准戳，生成期间快照变化则拒绝。
- `export_bib(task_id: str) -> bytes`　导出整篇正文引用的 BibTeX，生成后再次核对任务未变。
- `export_draft_docx(task_id: str, draft_id: str, expected_version: int) -> bytes`　导出单段 Word 字节，核对草稿版本与批准戳，生成期间快照变化则拒绝。
- `rehearsal_docx(task_id: str) -> bytes`　仅模拟任务且已批准时生成简式编号引用的彩排稿 Word。
- `export_docx(task_id: str, destination: Path) -> Path`　重读最新任务，导出前和发布前核验批准，在 SQLite 写锁内复核最新快照后原子替换 `.docx`；未批准抛出 `PermissionError`。

### [review/page.py](../review/page.py)

- `show_pdf(st, task_id, source, *, annotations=()) -> None`　按证据物理页渲染 PDF 并高亮引用/下划线批注；摘要证据显示文本。
- `render(task_id: str) -> None`　真实任务的「整篇导出」页面（由 `generation.page` 调用），只在全部正文段落已确认后显示确认与下载。

### 未标注返回类型的辅助函数

以下函数已实现，供页面与模块内部协作；在源码中未写返回类型标注：**core/navigation.py** 的 `navigate`、`review_button`；**literature/reading.py** 的 `reading_prompt`、`request_for`、`parse_result`、`local_terms`、`rank`、`passages`；**literature/annotations.py** 的 `for_paper`、`search_index`、`evidence_notes`、`save_mark`、`add`、`promote`、`demote`、`update_note`、`update_evidence_note`、`delete`；**literature/page.py** 的 `open_annotation`、`annotation_search_results`；**literature/reading_ui.py** 的 `search_box`、`overview`、`find_sentences`；**literature/notes_ui.py** 的 `editor`、`mark_editor`；**generation/live.py** 的 `provider`、`key_name`、`provider_label`、`configuration`、`valid_api_key`、`connection_body`、`test_connection`、`payload`、`estimate`、`send`；**generation/live_ui.py** 的 `import_sources`、`manual`、`discard_preview`、`begin_page`、`end_page`、`request_panel`、`writing_request`、`record`、`show_pending_requests`；**generation/demo.py** 的 `generate_demo`、`main`；**review/check_ui.py** 的 `panel`；**review/page.py** 的 `render_pdf`、`draft_download`、`pdf_viewer_key`；**review/trace.py** 的 `build`、`preview`、`append_evidence`。
