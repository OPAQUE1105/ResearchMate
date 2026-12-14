# B ｜文献检索、PDF 阅读、证据提取

**你负责从找到论文到保存可回查的原文。C 用你的证据生成内容，D 用你的数据核对引用。**

- [ ] **交付文献检索和导入页面。** 用 OpenAlex 搜索并选择论文，用 Crossref 核对 DOI 元数据。检索失败时允许手动录入并上传本地 PDF。
- [ ] **交付 PDF 阅读和证据选择功能。** 用 PyMuPDF 按页提取文字，允许用户选取、保存和回看原文。没有文本层时给出提示。
- [ ] **交给 C、D 一套演示材料。** 准备同一主题、允许演示的 3 篇英文 PDF，每篇至少选 1 条证据。每条附论文 ID、版本、作者、年份、题名、DOI（如有）、证据 ID、PDF 页码和原文。先给一条样例供两人开发。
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
| 正常流程 | | | | 待测 |
| 异常与恢复 | | | | 待测 |

- 版本、运行方法、交接对象与文件位置：
- 设计选择、备选方案与理由：
- AI 编程建议、人工修正和复测结果：
- 演示步骤、限制与备用方案：
