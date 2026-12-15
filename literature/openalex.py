"""使用 OpenAlex 搜索论文书目。"""

from os import getenv

from dotenv import dotenv_values
import requests

from core.config import ROOT
from core.models import Metadata
from literature.identifiers import normalize_doi


_WORKS = "https://api.openalex.org/works"
_FIELDS = "id,display_name,publication_year,doi,authorships,primary_location,biblio"


def _api_key() -> str:
    value = getenv("OPENALEX_API_KEY")
    if value is None:
        value = dotenv_values(ROOT / ".env", interpolate=False).get("OPENALEX_API_KEY")
    return (value or "").strip()


def _metadata(work: dict) -> Metadata | None:
    title = (work.get("display_name") or work.get("title") or "").strip()
    if not title:
        return None
    authors = [
        (ship.get("author") or {}).get("display_name")
        for ship in work.get("authorships") or []
    ]
    location = work.get("primary_location") or {}
    source = location.get("source") or {}
    biblio = work.get("biblio") or {}
    first = biblio.get("first_page")
    last = biblio.get("last_page")
    return Metadata(
        title=title,
        author="; ".join(name for name in authors if name),
        year=work.get("publication_year"),
        doi=normalize_doi(work.get("doi")),
        venue=source.get("display_name"),
        url=location.get("landing_page_url") or work.get("id"),
        volume=biblio.get("volume"),
        issue=biblio.get("issue"),
        pages=f"{first}–{last}" if first and last and first != last else first or last,
    )


def search_papers(query: str, *, limit: int = 10) -> list[Metadata]:
    """检索候选文献，不上传论文内容。"""
    query = query.strip()
    if not query:
        raise ValueError("请输入论文标题或关键词。")
    if not 1 <= limit <= 100:
        raise ValueError("OpenAlex 每页可返回 1–100 条结果。")
    api_key = _api_key()
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        response = requests.get(
            _WORKS, params={"search": query, "per_page": limit, "select": _FIELDS},
            headers=headers, timeout=(4, 12), allow_redirects=False,
        )
    except requests.RequestException:
        raise RuntimeError("无法连接 OpenAlex。请稍后重试，或从右侧导入本地 PDF。") from None

    if response.status_code == 429:
        raise RuntimeError("OpenAlex 当前达到请求限制。可稍后重试，或配置本地 OPENALEX_API_KEY。")
    if response.status_code in (401, 403):
        raise RuntimeError("OpenAlex 拒绝了检索请求。请检查本地 OPENALEX_API_KEY 或尝试本地导入。")
    if response.status_code != 200:
        raise RuntimeError(f"OpenAlex 检索失败（HTTP {response.status_code}）。")
    try:
        works = response.json()["results"]
        return [item for work in works if (item := _metadata(work)) is not None]
    except (ValueError, KeyError, AttributeError, TypeError):
        raise RuntimeError("OpenAlex 返回了无法读取的书目结果。") from None
