"""预览和 Word 共用相同的正文、引文、参考文献和双向证据索引。"""
from dataclasses import dataclass

from core.claims import SUPPORT, checks_for
from core.models import Paper
from literature.evidence import request_evidence
from review.citation import citation_plan, format_citation, format_reference


@dataclass
class Report:
    paragraphs: list[tuple[str, list[str]]]
    references: list[tuple[Paper, str, str]]
    points: list[tuple[str, str, str]]
    excerpts: list[tuple[str, str, str]]


def build(task, drafts, *, rehearsal=False):
    refs = dict.fromkeys(ref for d in drafts for ref in d.evidence_ids)
    sources = {ref: request_evidence(task, ref) for ref in refs}
    labels = {ref: f"E{i:02d}" for i, ref in enumerate(refs, 1)}
    papers = {paper.paper_id: paper for paper, _ in sources.values()}
    numbers = {pid: i for i, pid in enumerate(papers, 1)}
    plan = ([(p, "") for p in papers.values()] if rehearsal else citation_plan(list(papers.values())))
    suffixes = {paper.paper_id: suffix for paper, suffix in plan}
    backrefs = {ref: [] for ref in refs}
    paragraphs, points, excerpts = [], [], []
    for n, draft in enumerate(drafts, 1):
        pid = f"P{n:02d}"
        cited = [sources[ref] for ref in draft.evidence_ids]
        if rehearsal:
            citation = " ".join(f"[{numbers[p.paper_id]}，{_place(e)}]" for p, e in cited)
        else:
            unique = {p.paper_id for p, _ in cited}
            entries = [format_citation(papers[k], suffix=suffixes[k])[1:-1] for k in unique]
            citation = "(" + "; ".join(sorted(entries)) + ")"
        ids = "、".join(labels[r] for r in draft.evidence_ids)
        tag = f"{pid} · 段落 v{draft.version} · {ids}"
        paragraphs.append((tag, [text + " " + citation for text in (draft.claim, draft.english) if text]))
        for j, check in enumerate(checks_for(draft), 1):
            point = f"{pid}.{j:02d}"
            for ref in check.evidence_ids:
                backrefs[ref].append(point)
            links = "、".join(labels[r] for r in check.evidence_ids) or "未关联"
            points.append((f"{point} → {links} · {SUPPORT[check.support]}", check.text, check.english))

    for ref, (paper, item) in sources.items():
        linked = "、".join(backrefs[ref]) or "尚未分配到观点"
        title = f"{labels[ref]} · {paper.title}"
        citation = (f"[{numbers[paper.paper_id]}]" if rehearsal
                    else format_citation(paper, suffix=suffixes[paper.paper_id]))
        location = f"{citation} · 来源 v{item.paper_version} · {_place(item)} · 关联观点 {linked}"
        excerpts.append((title, location, item.text))

    references = []
    for paper, suffix in plan:
        if rehearsal:
            entry = " ".join(str(v) for v in (paper.author, paper.year, paper.title, paper.url or paper.doi) if v)
            text = f"[{numbers[paper.paper_id]}] {entry}"
        else:
            text = format_reference(paper, suffix=suffix)
        references.append((paper, suffix, text))
    return Report(paragraphs, references, points, excerpts)


def _place(item):
    return f"PDF 第 {item.page} 页（物理页码）" if item.page else "摘要（无物理页码）"


def preview(st, report):
    for tag, paragraphs in report.paragraphs:
        st.caption(tag)
        for text in paragraphs:
            st.text(text)
    st.markdown("**参考文献**")
    for _, _, text in report.references:
        st.text(text)
    with st.expander(f"证据附录 · {len(report.points)} 条观点 · {len(report.excerpts)} 条摘录"):
        for label, claim, english in report.points:
            st.caption(label)
            st.text("\n".join(t for t in (claim, english) if t))
        for title, location, quote in report.excerpts:
            st.text(title)
            st.caption(location)
            st.text(quote)


def append_evidence(document, report):
    heading = document.add_heading("证据附录", 1)
    heading.paragraph_format.page_break_before = True
    document.add_paragraph("P 表示正文段落，小数点后的编号表示段内观点。E 表示原文摘录。支持程度来自审核记录。")
    document.add_heading("观点与依据", 2)
    for label, claim, english in report.points:
        document.add_heading(label, 3)
        document.add_paragraph("\n".join(t for t in (claim, english) if t))
    document.add_heading("原文摘录", 2)
    for title, location, quote in report.excerpts:
        document.add_heading(title, 3)
        document.add_paragraph(location).paragraph_format.keep_with_next = True
        document.add_paragraph(quote, style="Quote")
