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

| 场景 | 操作与输入 | 预期 | 实测与证据 | 状态 |
|---|---|---|---|---|
| 正常流程 | | | | 待测 |
| 异常与恢复 | | | | 待测 |

- 版本、运行方法、交接对象与文件位置：
- 设计选择、备选方案与理由：
- AI 编程建议、人工修正和复测结果：
- 演示步骤、限制与备用方案：
