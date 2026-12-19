# C ｜Qwen 接入、摘要和跨篇综述生成

**你负责把 B 的证据变成可编辑、有出处的中文草稿，并验证模型输出的质量。**

- [ ] **交付 AI 写作页面和 Qwen 客户端。** 支持单篇摘要与跨篇中文综述。准备生成指令和完整请求预览，交给 D 的授权组件。调用前通过 D 的接口核验并消费一次性授权，再发送请求。超时后保留草稿，不自动重发。
- [ ] **交给 D 可审核的生成结果。** 每条观点附证据 ID、草稿版本和待审核状态。模型返回不存在的证据 ID 时，提示并阻止该内容进入审批。开发初期先提供一份标明“模拟”的样例。
- [ ] **交付演示样稿。** 用 B 的 3 篇论文准备每篇一份摘要和一段至少引用两篇论文的中文综述。保存一份真实生成结果供网络故障时展示。
- [ ] **交给 A 模型实测记录和展示页。** 至少尝试一次明确授权的真实调用，记录模型、耗时、Token 用量及可核算的费用。逐条人工检查观点，统计有原文支持的条数和总条数。若调用失败，写明失败原因和未验证项，模拟结果单独标注。

**验收**　用户可编辑生成内容，能从跨篇综述中的观点找到对应证据。真实调用、预存结果和模拟输出有清晰标记。

**上台讲 2.5 分钟**　演示请求预览、授权后生成和跨篇引用，解释一次模型实测结果与局限。

## 本模块接口

页面入口为 `render(task_id: str) -> None`。请使用 [共享模型](../core/models.py)，按 [接口约定](README.md) 实现以下函数。

- [generation/prompts.py](../generation/prompts.py)　`build_request`
- [generation/qwen_client.py](../generation/qwen_client.py)　`generate`
- [generation/summary.py](../generation/summary.py)　`parse_summary`
- [generation/synthesis.py](../generation/synthesis.py)　`parse_synthesis`

## 开发与交接

- 模块 [generation](../generation/)，入口 `page.py`，分支建议 `feature/generation`
- 测试 [test_generation.py](../tests/test_generation.py) · [接口约定](README.md) · [全组分工](../README.md)

### 离线模拟版

在仓库根目录运行 `python -m generation.demo`，无需第三方依赖即可生成三条摘要与两条综述观点，并将 JSON 保存到 data/exports。每次生成独立文件。

如需运行交互页面，在仓库根目录执行以下命令。仅运行本阶段页面和测试时，安装 Streamlit 即可。

```powershell
python -m pip install streamlit
python -m streamlit run app.py
python -m unittest discover -s tests -v
```

1. 在侧栏选择「AI 写作」。默认勾选三篇论文，展开证据查看英文片段和 PDF 页码。
2. 展开「完整请求预览」，核对模型为 mock、地址为 local://mock。点击「模拟生成」，获得两条可独立审核的综述观点。展开观点下的证据 ID，逐一核对来源。
3. 切换至「单篇摘要」，依次选择三篇论文并生成。每次追加草稿，已有内容保留。
4. 修改一条观点并保存，确认版本递增。下载 JSON 交给 D，关闭会话前请自行保留下载文件。

| 场景 | 预期与检查方法 |
|---|---|
| 三篇摘要、三种双篇组合及三篇综述 | 每条保留对应证据 ID，整篇综述覆盖至少两篇论文 |
| 只选一篇生成综述 | 提示至少选择两篇，保留已有草稿 |
| 未选引用、未知引用、过期版本、请求错配 | 整批阻止写入，避免部分无效内容进入审核 |
| 更改正文 | 版本加一，回到 pending，清除相关批准和最终批准 |
| live 模式、样例之外的原文 | 拒绝生成，无网络调用 |

**交接文件**

- [演示输入](../samples/video-physics-evidence.json) 来自 B 的 feature/literature 提交 e81996c，原路径为 samples/papers/video-physics/video-physics-evidence.json。副本可独立运行，无需本地 PDF。
- [模拟样稿](../samples/video-physics-mock.json) 为 Task 快照，含三条摘要和两条组成一段综述的观点。导入时将每条 Draft 的 evidence_ids 转为 tuple。均为 mock、v1、pending。
- [自动测试](../tests/test_generation.py) 包括模拟生成、引用校验、编辑和页面切换。

**范围和限制**

每篇只有一条英文证据，中文摘要仅概括片段。按原文匹配预写释义，避免改变勾选顺序导致引用错配。系统仅校验证据归属和版本，观点是否受原文支持仍需人工核对。页面使用独立的样例任务和会话缓存，尚未连接 A 的数据库、D 的审批或真实 Qwen。未实测模型耗时、Token、费用和生成质量。
