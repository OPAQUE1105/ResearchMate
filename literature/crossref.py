"""通过 Crossref 按 DOI 核对书目。"""

from urllib.parse import quote

import requests

from core.models import Metadata
from literature.identifiers import normalize_doi


def _year(work: dict) -> int | None:
    for field in ("published", "issued", "published-print", "published-online"):
        dates = (work.get(field) or {}).get("date-parts") or []
        if dates and dates[0] and type(dates[0][0]) is int:
            return dates[0][0]
    return None


def _metadata(work: dict, doi: str) -> Metadata:
    names = []
    for author in work.get("author") or []:
        name = ", ".join(part for part in (author.get("family"), author.get("given")) if part)
        if name or author.get("name"):
            names.append(name or author["name"])
    return Metadata(
        title=(work.get("title") or [""])[0],
        author="; ".join(names),
        year=_year(work),
        doi=doi,
        venue=(work.get("container-title") or [None])[0],
        url=work.get("URL") or f"https://doi.org/{doi}",
        volume=work.get("volume"),
        issue=work.get("issue"),
        pages=work.get("page"),
    )


def lookup_doi(doi: str) -> Metadata | None:
    """用 DOI 核对元数据，未找到返回 None。"""
    doi = normalize_doi(doi)
    if not doi:
        raise ValueError("请输入有效 DOI 或 doi.org 链接。")
    try:
        response = requests.get(
            f"https://api.crossref.org/works/{quote(doi, safe='')}",
            timeout=(4, 12), allow_redirects=False,
        )
    except requests.RequestException:
        raise RuntimeError("无法连接 Crossref。可以继续手动填写书目。") from None
    if response.status_code == 404:
        return None
    if response.status_code != 200:
        raise RuntimeError(f"Crossref 核对失败（HTTP {response.status_code}）。")
    try:
        work = response.json()["message"]
        if normalize_doi(work.get("DOI")) != doi:
            raise ValueError
        return _metadata(work, doi)
    except (ValueError, KeyError, AttributeError, TypeError, IndexError):
        raise RuntimeError("Crossref 返回的书目无法与请求的 DOI 对应。") from None
