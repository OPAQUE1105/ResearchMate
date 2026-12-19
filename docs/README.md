# 开发协作与接口约定

[全组分工](../README.md) · [A 任务管理](A_core.md) · [B 文献](B_literature.md) · [C 生成](C_generation.md) · [D 审核](D_review.md)

从共同的 main 创建各自的功能分支。每人维护自己的模块、测试和个人记录。公共入口、依赖和数据结构由 A 统一合并。

各模块提供 `page.render(task_id)`，调用 `database.load_task(task_id)` 后用返回的新快照继续工作。公共 [demo.json](../samples/demo.json) 只读，使用任务管理页复制样例时重新分配 ID。真实任务和关闭离线彩排的模拟任务调用 C、D 原入口。

| 提供方 → 使用方 | 约定 |
|---|---|
| A → 全员 | task_id 标识任务。各模块只访问当前任务的记录，保存后可恢复 |
| B → C、D | papers 保存来源，evidence 用 paper_id 和 paper_version 关联来源。page 从 1 开始，text 保留原文 |
| C → D → C | C 构造模型、指令与片段的请求预览。D 绑定当前请求并提供一次性授权接口。C 在校验并消费授权后发送，重试需重新授权 |
| C → D | drafts 中每条观点用 evidence_ids 关联证据，初始状态 pending。mode 为 mock 的任务仅用于模拟 |
| D → A | 保存审批关联的草稿和来源版本。正文或相关证据变化后重新审批 |

首次合并用一篇本地 PDF 和模拟生成验证导入、审核、导出、重开。正式彩排用三篇真实论文。每次合并附运行步骤、测试结果和未完成项，录屏时隐藏密钥。

## 从哪里开始

- A 维护 [公共类型](../core/models.py)、配置、任务持久化和页面导航。B、C、D 直接导入公共类型，业务代码放在各自目录。四个页面都保留 `render(task_id: str) -> None`，由 `app.main() -> None` 调用。
- 下面的函数都已声明，尚未实现的函数会抛出 `NotImplementedError`。独立开发时先用手工构造的数据或测试替身，不能把模拟结果当作真实运行记录。
- ID 为非空字符串，由创建方生成且不可复用。每条记录只属于一个任务。外部元数据用 Metadata，加入任务后用 Paper。作者按原始顺序用分号分隔，未知年份为 None。生产代码不要用页面展示顺序当 ID。
- Task 是整份任务快照。其余记录为不可变数据，更新时生成新对象。JSON 中的 evidence_ids 是数组，转成 Draft 时使用 tuple。原文证据不可原地修改，更新时生成新 ID。PDF、元数据改变时递增 Paper.version。修改观点时递增 Draft.version。
- 调用方把新记录加入 Task，或接收返回的新 Task，再通过 save_task 保存。新任务 revision 为 0，保存后使用返回的递增版本。保存时拒绝跨任务引用和版本冲突。授权函数自行持久化，调用后要重读任务，禁止旧快照恢复已消费许可。
- B 提供来源与证据，C 的请求只能引用当前选中且有效的证据。单篇摘要用 summary，综述用 synthesis。C 解析时核对 request_id、task_id 和所选证据，初始状态 pending。超时、请求结果未知或重试均需新 ID 与新许可。
- D 的授权只允许 pending → allowed / denied，allowed → revoked / consumed，pending 也可撤销。请求指纹覆盖完整预览、来源版本和任务。校验和消费必须在同一次数据库事务中完成，冲突时停止发送。网络等待发生在提交后。
- 批准记录绑定内容、证据、来源版本和文件指纹。逐条批准后再批准最终导出。只导出选入正文的 synthesis 观点，排除 rejected 和单篇摘要，空正文或存在 pending 正文时阻止导出。修改后重算批准有效性。
- 异常约定为 KeyError 表示记录不存在，ValueError 表示输入或引用不合法，PermissionError 表示未获授权或批准，RuntimeError 表示版本冲突或服务失败。页面需要提示用户，避免泄露密钥。

## 可运行的本地读写示例

在仓库根目录运行。此例只写一个新的模拟任务，使用合成摘要作为证据，不依赖网络或 PDF。审批步骤由测试模拟，真实页面必须先获取用户决定。

```python
from core import database as db, task_manager as tm, rehearsal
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
task = rehearsal.review_claim(task, draft.draft_id, draft.claim, approve=True)
task = rehearsal.approve_export(task)
saved = tm.open_task(task.task_id)
assert saved == task
assert saved.papers[0].paper_id == saved.evidence[0].paper_id
assert saved.evidence[0].evidence_id in saved.drafts[0].evidence_ids
assert saved.approvals[0].draft_version == saved.drafts[0].version
assert saved.approvals[-1].draft_id is None
```

**D 的事务接口**　使用 `db.update_task(task_id, change)`。回调收到最新快照，须在回调中核对请求、来源和许可，返回更新后的 Task。抛出异常时整笔回滚。回调内不嵌套数据库写入，提交返回后才能发起网络请求。[双线程示例](../tests/test_core.py) 验证同一授权只有一个消费者成功。数据库检查状态转移和记录归属，业务指纹计算和请求核验仍由 D 负责。

已有来源升级时历史证据保留，受影响的已批准观点退回 pending，其他观点的批准保留。旧快照写入抛出 RuntimeError。刷新后须重新确认修改内容，不能只改 revision 重试。

## 正式模块交接调用示例

以下为接口实现后的调用顺序。假设已有本地 PDF，且用户已选择原文。真实调用时必须在界面获取用户决定。示例中的变量需由页面传入。

```python
from core import database as db, task_manager
from literature import pdf_parser, evidence
from generation import prompts, qwen_client, synthesis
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
request = prompts.build_request(task, "synthesis", selected_ids, model=model, endpoint=endpoint)
consent.preview_request(request)
# 先展示请求，再等待用户点击。generate 内部调用 consume_consent，仅消费一次。
decision = consent.decide_consent(request, allow=user_allowed)
if decision.status == "allowed":
    result = qwen_client.generate(request)
    task = db.load_task(task.task_id)
    task.drafts.extend(synthesis.parse_synthesis(task, request, result))
    task = db.save_task(task)

# 单独的审核操作，每次只处理用户当前选中的一条。
task = db.load_task(task.task_id)
task = db.save_task(approval.review_draft(task, draft_id, approve=user_approved))
# 全部审核后，再由用户点击最终批准。
if user_confirmed_export:
    task = db.save_task(approval.approve_export(task))
    exporter.export_docx(task.task_id, destination)
```

## 函数清单

下列签名与对应 Python 文件一致。调整接口时同步更新本页和调用方。

### [core/config.py](../core/config.py)

- `load_settings() -> dict[str, str]`　读取本机环境配置，缺失项不返回。密钥仅供后端使用。

### [core/database.py](../core/database.py)

- `init_db(path: Path = DATA_DIR / "researchmate.sqlite3") -> None`　初始化本次运行使用的数据库，重复执行不清空数据。
- `list_tasks() -> list[tuple[str, str]]`　列出任务 ID 与名称。
- `load_task(task_id: str) -> Task`　按 ID 读取完整快照，找不到时抛出 KeyError。
- `save_task(task: Task, *, context: tuple[str, str, list[str]] | None = None) -> Task`　按 revision 原子保存，拒绝过期写入及回滚已消费授权。可在同一事务保存草稿 ID、原写作意图及近期修改要求；这些上下文不进入导出。
- `delete_task(task_id: str) -> None`　删除已由用户确认的任务，隔离其他任务。
- `update_task(task_id: str, change: Callable[[Task], Task]) -> Task`　在单个写事务中读取并更新任务。

### [core/task_manager.py](../core/task_manager.py)

- `create_task(name: str, *, mode: Mode = "mock") -> Task`　生成任务 ID 并保存新任务。
- `open_task(task_id: str) -> Task`　打开任务并核对托管来源文件。
- `remove_task(task_id: str, *, confirmed: bool) -> None`　仅在确认后删除任务及本任务独占文件。

### [literature/openalex.py](../literature/openalex.py)

- `search_papers(query: str, *, limit: int = 10) -> list[Metadata]`　检索候选文献，不上传论文内容。

### [literature/crossref.py](../literature/crossref.py)

- `lookup_doi(doi: str) -> Metadata | None`　用 DOI 核对元数据，未找到返回 None。

### [literature/pdf_parser.py](../literature/pdf_parser.py)

- `extract_pages(path: Path) -> dict[int, str]`　按物理页码提取 PDF 文本，保留空白页，没有文本层时抛出 ValueError。
- `import_paper(task: Task, metadata: Metadata, pdf: Path | None = None) -> Paper`　分配论文 ID，托管可选 PDF 并记录指纹，返回尚未保存的论文。
- `replace_paper(paper: Paper, metadata: Metadata, pdf: Path | None = None) -> Paper`　保留 ID 并递增来源版本，未提供新 PDF 时保留原文件。

### [literature/evidence.py](../literature/evidence.py)

- `create_evidence(task: Task, paper_id: str, page: int, text: str) -> Evidence`　核对页码与原文，返回带新 ID 的 PDF 证据。
- `create_abstract_evidence(task: Task, paper_id: str, abstract: str, text: str) -> Evidence`　核对已确认的摘要原文，标记来源为 abstract。
- `resolve_evidence(task: Task, evidence_id: str) -> tuple[Paper, Evidence]`　核对归属、版本及可用性，返回来源与证据。

### [generation/prompts.py](../generation/prompts.py)

- `build_request(task: Task, kind: Kind, evidence_ids: tuple[str, ...], *, model: str, endpoint: str, max_tokens: int = 2048, intent: str = "", include_context: bool = True) -> GenerationRequest`　生成新请求 ID 与完整预览。勾选的原文摘录是唯一可引用证据；真实模式的意图写作可附少量本机选出的 PDF 背景，不包含全文。

### [generation/qwen_client.py](../generation/qwen_client.py)

- `generate(request: GenerationRequest) -> GenerationResult`　模拟模式只返回本地样例。真实请求发送前调用 D 的 consume_consent，失败不重发。

### [generation/summary.py](../generation/summary.py)

- `parse_summary(task: Task, request: GenerationRequest, result: GenerationResult) -> Draft`　验证请求和单篇证据，生成一条待审核摘要。

### [generation/synthesis.py](../generation/synthesis.py)

- `parse_synthesis(task: Task, request: GenerationRequest, result: GenerationResult) -> list[Draft]`　按观点解析跨篇综述，拒绝未知或未经选择的证据 ID。

### [review/consent.py](../review/consent.py)

- `preview_request(request: GenerationRequest) -> Consent`　保存待授权记录，预览显示完整请求，不发起外部调用。
- `decide_consent(request: GenerationRequest, *, allow: bool) -> Consent`　按用户决定保存允许或拒绝的结果，须匹配预览。
- `revoke_consent(task_id: str, request_id: str) -> Consent`　撤销尚未发送的授权。
- `consume_consent(request: GenerationRequest) -> Consent`　核对最新来源、请求指纹与许可，原子消费并提交，失败抛出 PermissionError。

### [review/approval.py](../review/approval.py)

- `create_manual_draft(task: Task, claim: str, evidence_ids: tuple[str, ...]) -> Draft`　创建待审核人工观点，拒绝外发时仍可使用。
- `edit_draft(task: Task, draft_id: str, claim: str, evidence_ids: tuple[str, ...]) -> Task`　更新观点并递增版本，清除相关批准。
- `review_draft(task: Task, draft_id: str, *, approve: bool) -> Task`　按用户决定批准或拒绝一条观点，记录对应版本。
- `invalidate_stale(task: Task) -> Task`　清除失效批准并保留无关记录，来源或证据变更后调用。
- `approve_export(task: Task) -> Task`　核对所有纳入正文的观点，记录当前导出快照的最终批准。
- `can_export(task: Task) -> bool`　复核最终批准、正文与来源是否仍匹配。

### [review/citation.py](../review/citation.py)

- `format_citation(paper: Paper, *, suffix: str = "") -> str`　输出 APA 7 文内引用，suffix 用于同作者同年消歧。
- `format_reference(paper: Paper, *, suffix: str = "") -> str`　生成参考文献条目，缺失信息不得编造。

### [review/exporter.py](../review/exporter.py)

- `export_docx(task_id: str, destination: Path) -> Path`　重读最新任务，导出前和发布前核验批准，未批准抛出 PermissionError，成功返回文件路径。
