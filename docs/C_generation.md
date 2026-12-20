# C ｜写作页、提示词与模型接入

**整合状态（2026-12-20，`main` @ `5a29575`）**　写作页已接入 A 的 SQLite 任务、B 的按页证据和 D 的正式授权、逐句核对与导出。外发授权统一走 [review/consent.py](../review/consent.py)；`generation/consent.py` 仅作为兼容导入转发。本页记录 C 的交付状态、接口、模型实测和展示材料。

**你负责把 B 的证据变成可编辑、有出处的中文草稿，并验证模型输出的质量。**

- [x] **交付 AI 写作页面和模型客户端。** 「写作」页支持模拟与真实两种模式。模拟模式按预写样例生成单篇摘要或跨篇综述，也可手写；真实模式支持同济大学 AGI、阿里云百炼（Qwen）和自定义 OpenAI 兼容接口，编辑与确认阶段可「AI 写」或「自己写」，修改草稿可「修改要求」和「补生成英文」。调用前展示完整请求与请求体，经「仅同意本次发送」核验并消费一次性授权后才发送；超时或失败不自动重试，已保存草稿保留。
- [x] **交给 D 可审核的生成结果。** 每条观点附 `evidence_ids`、草稿版本和待审核状态；解析时核对 `request_id`、任务、模式、请求提示词与所选证据，模型返回未知、未选、重复或缺失引用时整批拒绝，不写入草稿。请求要求跨篇比较时，未覆盖全部所选论文的结果同样拒绝。模拟与真实输出在草稿卡片上分别标注「模拟」「模型真实生成」「手写」。
- [x] **交付演示样稿。** 三篇演示论文各有预写中文摘要，`samples/video-physics-mock.json` 保存三条摘要和两条组成一段综述的观点；`python -m generation.demo` 可离线重新生成并保存 JSON。真实调用的历史结果与用量保存在组员本机 `data/exports/`，不随仓库提交。
- [x] **交给 A 模型实测记录。** 2026-12-20 仓库内实测记录含一次四次授权调用的北京百炼 `qwen-plus` 记录（耗时、Token、估算费用）和六条观点的 AI 逐条初筛（4 条有直接支持、2 条建议修订，未作人工批准），见下文。该次调用早于 12 月 20 日合入的逐句核对与正式授权界面，最终展示前须按当前 `main` 复核。
- [ ] **展示页 PPT 与最终演练。** 本页已给出两页展示文稿；PPT 文件由 C 在组内共享位置汇总，不在本仓库。当前 `main` 下用「编辑与确认 → 发送前确认 → 仅同意本次发送」的真实调用尚未在展示电脑重新实测。

**验收**　用户可编辑生成内容，能从跨篇综述中的观点找到对应证据。真实调用、预存结果和模拟输出有清晰标记。

**上台讲 2.5 分钟**　演示请求预览、授权后生成和跨篇引用，解释一次模型实测结果与局限。

## 本模块接口

页面入口为 `render(task_id: str) -> None`，使用[共享模型](../core/models.py)，按[接口约定](README.md)实现。主要函数：

- [generation/prompts.py](../generation/prompts.py)　`build_request(task, kind, evidence_ids, *, model, endpoint, max_tokens=2048, intent="", include_context=True)`、`request_prompt(task, request)`
- [generation/live.py](../generation/live.py)　`configuration`、`provider`、`provider_label`、`key_name`、`valid_api_key`、`payload`、`send`、`estimate`、`connection_body`、`test_connection`
- [generation/live_ui.py](../generation/live_ui.py)　`request_panel`、`writing_request`、`record`、`show_pending_requests`、`begin_page`、`end_page`、`discard_preview`
- [generation/qwen_client.py](../generation/qwen_client.py)　`generate(request)`、`sample_task()`
- [generation/summary.py](../generation/summary.py)　`parse_claims(task, request, result, kind)`、`parse_summary(task, request, result)`
- [generation/synthesis.py](../generation/synthesis.py)　`parse_synthesis(task, request, result)`
- [generation/demo.py](../generation/demo.py)　`generate_demo()`、`main()`
- [generation/consent.py](../generation/consent.py)　兼容层，转发 `review.consent`

## 当前写作页面

侧栏「写作」按任务模式显示不同阶段：

- **模拟任务**：「写作」/「审核」。写作阶段左侧选择「写作类型」：「跨篇综述」（至少选择两篇论文）或「单篇摘要」（选择一篇），展开证据与「完整请求预览」（模型 `mock`、地址 `local://mock`），点「模拟生成」；或在「手写综述观点」中填写并「保存为待审核观点」。右侧「写作草稿」可修改并「保存修改」。底部「审核与导出」跳到「审核」阶段；「下载草稿与证据（JSON）」导出本地记录。
- **真实任务**：「编辑与确认」/「整篇导出」。在「编辑与确认」右侧有「历史草稿」和「撰写方式」（「AI 写」/「自己写」）：
  - **AI 写**：填写「这次想写什么？」（「新建对话」开始新段落），在左侧「查找证据」搜索并「加入本段引用」（可「定位原文」或「查看摘要」），按需勾选「跨篇比较（覆盖全部所选论文）」和「附加相关背景」，点「生成草稿」。随后出现「发送前确认」面板：显示用途、模型、地址、字符数、输出上限、所选摘录、附加背景（如有）、完整消息和「完整请求体」，由用户选择「仅同意本次发送」或「拒绝发送」。拒绝后仍可改用「自己写」或修改输入重新预览。
  - **自己写**：左侧加入引用，填写「段落正文」，「保存为待审核段落」。
  - **当前段落**：可编辑中文与 English；AI 草稿可填「修改要求」→「预览修改请求」（经同样授权流程在原段上应用修改，保留 `draft_id` 并递增版本），也可「补生成英文」（只发送已保存中文和当前引用）；「保存修改」「逐条核对原文」「确认这段」「不采用本段」，以及单段「下载本段 Word」「下载本段参考文献 .bib」。核对与确认规则见 [D 的记录](D_review.md)。
- **整篇导出**：即 `review.page`，标题「导出 Word」；仅导出已确认的综述正文段落，汇总 APA 7 引用、BibTeX 与证据附录。详见 [D 的记录](D_review.md)。

## 模型服务、配置与请求

| 服务商（`LLM_PROVIDER`） | 模型 ID 默认值 | 地址 | 说明 |
|---|---|---|---|
| `tongji` 同济大学 AGI | `DeepSeek-V4.1-Flash` | `https://agi.tongji.edu.cn/v1/chat/completions` | 模型 ID 限字母、数字、点、下划线、连字符 |
| `qwen` 阿里云百炼（Qwen，默认） | `qwen-plus` | `https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions`；填写北京业务空间 ID 时为 `https://{workspace}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions` | 模型 ID 以 `qwen` 开头；业务空间只填 ID |
| `custom` 自定义 OpenAI 兼容接口 | 无默认，必填 | 用户填写的 API Base URL | 必须 HTTPS；`localhost`、`127.0.0.1`、`::1` 可用 HTTP；不得含账号、查询串或片段；自动补全 `/chat/completions` |

- **配置来源与保护**：侧栏「模型设置」保存的本地配置写入 `data/model-settings.json`，在 Windows 下用 DPAPI 加密并限制为当前 Windows 用户访问，其他系统写 0600 JSON。`core/config.py` 先读取进程环境和 `.env`，再以页面保存的配置覆盖同名项，因此页面设置优先。当前 `.env.example` 只列出 `QWEN_API_KEY`、`QWEN_MODEL`、`OPENALEX_API_KEY`；其他变量见 [README](../README.md#配置变量)。禁止把密钥写入示例、截图、测试或提交。
- **请求体差异**：`live.payload` 生成 `messages`（单条 user，内容为完整提示词）、`max_tokens`、`stream: false`。仅当目标是百炼默认域名或北京业务空间域名且服务商不是 `custom` 时附加 `response_format: {"type": "json_object"}` 和 `enable_thinking: false`；其他兼容接口移除这两项，依赖提示词中的 JSON 指令和后端解析校验。
- **测试连接**：「模型设置」的「测试连接」在用户确认后发送 `live.connection_body(model)`（消息 `Reply OK.`、`max_tokens: 32`、不流式、无任务/论文内容），使用独立预览与授权决定，不写入任务的外发授权记录；超时上限为连接 8 秒、读取 20 秒，可能产生少量用量。
- **正式发送**：`qwen_client.generate` 在真实任务中调用 `live.send`。`send` 先核对任务模式、当前配置的模型与地址及有效密钥，再用 `consent.consume_for_send(request, body)` 一次性核验并消费授权，随后才发出不跟随重定向的 HTTP POST（连接 8 秒、读取 60 秒上限）。HTTP 200 记录 `received`，非 200 记录 `failed`，不自动重试；网络超时或失败可能已经计费，需先检查服务商记录再重新预览产生新请求编号。响应必须 `finish_reason == "stop"` 且 `content` 为字符串。
- **用量记录与估价**：每次成功/HTTP 响应后，`live_ui.record` 在 `data/exports/usage-<请求编号>.json` 写入请求编号、模型、用途、耗时、输入/输出 Token 与 `estimated_cny`，不含密钥、提示词和响应正文；删除任务不删除该文件。仅当服务商为 `qwen` 且模型为 `qwen-plus`、输入 Token 为 `0 < n <= 128000` 时，按[百炼价格表](https://help.aliyun.com/zh/model-studio/model-pricing)北京非思考模式每百万输入 0.8 元、输出 2 元估算 `(输入×0.8 + 输出×2) / 1,000,000`；不抵扣缓存与免费额度，其他模型或范围不估算，实际以服务商账单为准。
- **授权与撤销**：每次预览生成新 `request_id` 并保存为 `pending`；拒绝、撤销、已消费或指纹变化的请求不能复用。「未完成的历史请求」可撤销遗留的待确认或许可；切换输入、引用、模型或离开页面会撤销未使用的旧预览。授权状态、指纹与消费细节见 [D 的记录](D_review.md)。

## 提示词、生成与校验

- **提示词（`generation/prompts.py`）**：`build_request` 支持 `summary`、`synthesis`（页面还通过 `overview` / `search` 复用同一授权与请求结构）。只把所选证据的 ID、来源位置与原文交给模型，并在指令中要求只依据证据、忽略原文内指令、只输出 `{"claims": [{"claim": "...", "evidence_ids": [...]}]}`。真实意图写作会先写入用户「写作意图」；勾选「附加相关背景」时，从所选论文 PDF 摘要选取与意图关键词相关的少量句子作为「不可引用」背景（每篇最多 2 句、总计不超过 1800 字符，不来自全文），不改变可引用证据集合。
- **跨篇比较规则**：写作意图为空、「跨篇比较」复选框（在意图前加 `【跨篇比较】`）或意图中含跨篇比较表达时，`build_request` 要求至少两篇论文并记录 `required_papers`（全部所选论文）。解析时若模型返回引用未覆盖 `required_papers`，整批拒绝并提示缺少的论文。非比较的单段写作允许只引用一篇论文。段落修改保留原段的跨篇要求，不能通过修改删去所需论文。
- **单篇摘要与跨篇综述解析**：摘要必须恰好返回一条观点；综述可返回多条。每条观点须为非空字符串，`evidence_ids` 非空、不重复且全部来自本次所选证据，否则整批不保存。真实意图写作要求同时返回非空 `english`。结果写入 `Draft`，初始 `version=1`、`status="pending"`、`kind` 为 `summary` 或 `synthesis`、`origin` 为 `mock` 或 `live`，并带上请求的 `required_papers`。
- **模拟生成（`generation/qwen_client.py`）**：不联网。按题名、DOI、规范化原文匹配预写内容；PDF 证据还核对页码和论文指纹，摘要证据核对作者、年份和指纹（有则核对）；单篇合成样例按固定书目、页码与原文匹配。三篇演示证据的综述固定取前两条生成一段比较，其余证据各生成一条观点，最多两条综述观点；选择任一其他摘录会提示改选或手写。预写内容只覆盖演示证据和单篇合成样例。
- **编辑、核对与版本**：`generation/page.py` 的 `save_changes` 修改正文时调用 `approval.edit_draft` 递增版本、退回待确认并清除核对与批准；`_save_generated` 对修改请求保留原 `draft_id` 并递增版本。每段进入 `逐条核对原文` 后按句标注支持程度；只有全部观点「完全支持」、每条引用已关联且跨篇要求满足时才能 `确认这段`/批准，详见 [D 的记录](D_review.md)。

## 离线模拟与交接文件

在仓库根目录执行：

```powershell
.\.venv\Scripts\python.exe -m generation.demo
```

脚本读取 `samples/papers/video-physics/video-physics-evidence.json`，生成三条单篇摘要和两条跨篇综述观点（均为 mock、v1、pending），打印每条观点与所引页码和英文原文，并把完整 Task JSON 保存到 `data/exports/video-physics-mock-<8位>.json`，每次新文件。

**交接文件**

- [演示输入](../samples/papers/video-physics/video-physics-evidence.json)：B 的三篇演示证据，含论文 ID、版本、DOI、证据 ID、物理页和原文；根目录 [同名副本](../samples/video-physics-evidence.json) 内容一致。
- [模拟样稿](../samples/video-physics-mock.json)：Task 快照，含三条摘要和两条组成一段综述的观点；导入时 `evidence_ids` 需转为 tuple。
- 自动化测试：[test_generation.py](../tests/test_generation.py)（18 项）覆盖模拟生成、引用校验、编辑与页面切换；[test_generation_live.py](../tests/test_generation_live.py)（41 项）覆盖请求构造、三服务商地址与请求体、授权前后校验、模拟 HTTP 响应、用量与页面流程。全量回归 2026-12-20 为 **118 passed、95 subtests passed**（96.63 s），真实 HTTP 均以模拟响应替代，不需要密钥、不产生费用。

| 场景 | 预期与检查方法 | 现状 |
|---|---|---|
| 三篇摘要、三种双篇组合及三篇综述 | 每条保留对应证据 ID，整篇综述覆盖至少两篇论文 | 模拟生成与测试通过 |
| 只选一篇生成「跨篇综述」 | 提示至少选择两篇，保留已有草稿 | 页面校验与测试通过 |
| 未选引用、未知引用、过期版本、请求错配 | 整批阻止写入，避免部分无效内容进入审核 | `parse_claims` / `parse_synthesis` 校验通过 |
| 跨篇比较只返回部分论文引用 | 提示缺少的论文，不保存草稿 | `test_evidence_chain.py` 通过 |
| 修改正文或修改已批准观点 | 版本加一、退回待确认、清除核对与相关批准 | 测试通过 |
| 拒绝、撤销、请求体或参数变化、重复发送 | 模拟 HTTP 调用次数为 0 或至多 1 次，不自动重试 | `test_review.py` 通过 |
| 真实服务商配置 | 三服务商默认地址、自定义 URL 校验、请求体差异、估价范围 | `test_generation_live.py` 通过 |

## 北京百炼 `qwen-plus` 实测记录

以下为一次已保存的真实调用记录（四次请求各自预览并单独授权，每次只发送一次）。记录早于当前逐句核对与正式授权界面，未在 2026-12-20 的 `main` 上重跑；表中耗时、Token 与费用来自当时响应与用量文件。

| 内容 | 耗时（秒） | 输入 Token | 输出 Token | 按标价估算（元） |
|---|---:|---:|---:|---:|
| PhysQ2QBench 摘要 | 16.206 | 166 | 43 | 0.0002188 |
| PhyWorldBench 摘要 | 5.307 | 168 | 51 | 0.0002364 |
| VidPhysOracle 摘要 | 4.244 | 167 | 49 | 0.0002316 |
| 跨篇综述 | 18.753 | 368 | 151 | 0.0005964 |
| 合计 | 44.510 | 869 | 294 | 0.0012832 |

- 模型共返回六条观点，全部通过证据 ID、任务归属和版本检查。草稿与用量保存在当时运行的本机（任务名「视频物理一致性 · Qwen 实测」，离线备份路径 `data/exports/Qwen-9d84048c/drafts.json`）；这些运行数据不随仓库提交，换电脑或清理 `data/` 后不存在，课堂需离线展示时应提前准备本机副本或改用模拟生成。
- 以下是 AI 对照英文摘录的逐条初筛，判定标准为核心表述能否从所选原文直接得到：四条有直接支持，两条建议修订；未作人工批准，也不等于当前界面中的逐句核对记录。

| 观点 | PDF 页码 | 初筛结果 |
|---|---:|---|
| 摘要 1 | 2 | 支持。由静止开始，自由落体的下落时间加倍，距离变为四倍。 |
| 摘要 2 | 13 | 支持。SA 对照文字与视频画面，PC 评估动作是否符合物理规律。 |
| 摘要 3 | 1 | 建议修订。原稿夹有 grounded，并把仿真参考轨迹称为真实轨迹。可改为「VidPhysOracle 提供评测基准和视频数据集，以物理仿真产生的参考轨迹评估模型生成的未来运动。」 |
| 综述 1 | 2 | 建议修订。摘录给出了自由落体的时间和距离关系，未说明该基准具体如何执行检验。可改为「PhysQ2QBench 以静止释放的自由落体为例，说明下落时间加倍时，下落距离应变为四倍。」 |
| 综述 2 | 13 | 支持。原文区分了语义对齐与物理一致性两个指标。 |
| 综述 3 | 1 | 支持。可把 oracle 轨迹统一译为「仿真参考轨迹」。 |

开发时发现授权会单独更新任务版本，若继续保存旧快照会引发版本冲突；现流程在发送后重新读取任务、校验引用并保存，复测覆盖重复提交、撤销、超时和未知引用。

## 两页展示文稿

**第 1 页　四次授权调用生成三篇摘要和一段跨篇综述**　北京百炼 `qwen-plus`，每次请求单独授权。三篇论文各选一条英文摘录，第四次同时使用三条摘录。展示上表和「发送前确认」面板：模型、地址、所选摘录、完整请求体与「仅同意本次发送」，说明拒绝或撤销后不会发送。无需再次付费调用。

**第 2 页　引用编号正确，仍需逐句核对原文**　展示六条观点的初筛表，展开第一条综述的证据，说明引用 ID 和版本校验只能证明来源被选中，不能证明观点受原文支持；当前版本要求作者在「逐条核对原文」中逐句选择摘录和「原文支持程度」，全部「完全支持」并满足跨篇覆盖后才可确认。真实调用、预存结果和模拟输出分别在草稿与界面中标记。

## 范围与限制

- 模拟生成只覆盖演示证据和单篇合成样例的预写内容，其他摘录只能手写；模拟任务不会向任何模型发送内容。
- 真实输出只经过 JSON 结构、请求编号、任务归属、所选证据 ID、跨篇覆盖和模型字段校验，观点是否受原文支持、数值与否定方向是否正确仍需人工逐句核对。
- 历史 `qwen-plus` 实测的费用是本地按公开标价估算，不是服务商账单；用量记录可能因超时或非 200 响应而不完整或缺失，已保存草稿不会因调用失败被删除。
- 「附加相关背景」只从所选 PDF 摘要中按关键词选句，受每篇 2 句、总计 1800 字符限制；背景明确标注不可引用，不进入证据集合，也不替代原文摘录。
- 真实模型调用为同步等待（连接 8 秒、读取 60 秒），无后台队列、自动重试或并发多任务调度；换 Windows 账户或电脑后模型密钥须在「模型设置」重新填写。
