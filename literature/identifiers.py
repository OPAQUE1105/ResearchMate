"""文献来源标识。"""

import re
from urllib.parse import unquote, urlsplit


_DOI = re.compile(r"10\.\d{4,}(?:\.\d+)*/[^\s\x00-\x1f\x7f]+", re.IGNORECASE)


def normalize_doi(value: str | None) -> str | None:
    """接受 DOI、doi: 前缀或 DOI 链接，返回可比较的 DOI。"""
    if not isinstance(value, str):
        return None
    doi = value.strip()
    if doi.lower().startswith(("https://", "http://")):
        try:
            url = urlsplit(doi)
            if url.hostname not in {"doi.org", "dx.doi.org"}:
                return None
        except ValueError:
            return None
        doi = unquote(url.path.lstrip("/"))
    elif doi.lower().startswith("doi:"):
        doi = doi[4:].strip()
    return doi.lower() if _DOI.fullmatch(doi) else None
