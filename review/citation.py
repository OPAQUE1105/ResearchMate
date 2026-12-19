"""APA 7 文内引用与参考文献，保留缺失字段。"""
from core.models import Paper


def authors(paper: Paper) -> list[str]:
    return [name.strip() for name in paper.author.split(";") if name.strip()]


def _surname(name: str) -> str:
    return name.split(",", 1)[0].strip() if "," in name else name.split()[-1]


def _reference_name(name: str) -> str:
    if "," in name:
        family, given = name.split(",", 1)
    else:
        pieces = name.split()
        family, given = pieces[-1], " ".join(pieces[:-1])
    initials = " ".join(part[0] + "." for part in given.replace(".", " ").split())
    return f"{family.strip()}, {initials}" if initials else family.strip()


def _year(paper: Paper, suffix: str) -> str:
    return str(paper.year) + suffix if paper.year else "n.d." + ("-" + suffix if suffix else "")


def format_citation(paper: Paper, *, suffix: str = "") -> str:
    names = [_surname(name) for name in authors(paper)]
    if not names:
        label = f'“{paper.title}”'
    elif len(names) > 2:
        label = names[0] + " et al."
    else:
        label = " & ".join(names)
    return f"({label}, {_year(paper, suffix)})"


def reference_parts(paper: Paper, suffix: str = "") -> list[tuple[str, bool]]:
    names = [_reference_name(name) for name in authors(paper)]
    if len(names) > 20:
        author = ", ".join(names[:19]) + ", … " + names[-1]
    elif len(names) > 1:
        author = ", ".join(names[:-1]) + ", & " + names[-1]
    else:
        author = names[0] if names else ""
    title = paper.title.rstrip(".")
    year = _year(paper, suffix)
    prefix = f"{author.rstrip('.')}. ({year}). {title}." if author else f"{title}. ({year})."
    parts = [(prefix, False)]
    if paper.venue:
        parts.append((" " + paper.venue, True))
    if paper.volume:
        parts.append((", " + paper.volume, True))
    if paper.issue:
        parts.append((f"({paper.issue})", False))
    if paper.pages:
        parts.append((", " + paper.pages, False))
    if paper.venue or paper.volume or paper.issue or paper.pages:
        parts.append((".", False))
    doi = (paper.doi or "").removeprefix("https://doi.org/").removeprefix("doi:").strip()
    url = "https://doi.org/" + doi if doi else paper.url
    if url:
        parts.append((" " + url, False))
    return parts


def format_reference(paper: Paper, *, suffix: str = "") -> str:
    return "".join(text for text, _ in reference_parts(paper, suffix))


def citation_plan(papers: list[Paper]) -> list[tuple[Paper, str]]:
    groups = {}
    for paper in sorted(papers, key=lambda p: (p.author.casefold(), p.year or 0, p.title.casefold(), p.paper_id)):
        groups.setdefault(format_citation(paper), []).append(paper)
    plan = []
    for group in groups.values():
        if len(group) > 26:
            raise ValueError("同名同年引用超过 26 条，请人工核对。")
        for i, paper in enumerate(group):
            plan.append((paper, chr(97 + i) if len(group) > 1 else ""))
    return plan
