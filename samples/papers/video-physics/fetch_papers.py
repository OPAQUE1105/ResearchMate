"""从 arXiv 获取演示样例引用的定版 PDF。"""

from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


DIRECTORY = Path(__file__).resolve().parent
FIXTURE = DIRECTORY / "video-physics-evidence.json"
ARXIV_VERSION = re.compile(r"/abs/(\d{4}\.\d{4,5}v[1-9]\d*)")


def fetch_paper(record: dict[str, str]) -> str:
    destination = DIRECTORY / Path(record["pdf_path"]).name
    expected = record["sha256"]
    if destination.exists():
        if sha256(destination.read_bytes()).hexdigest() == expected:
            return f"已就绪：{destination.name}"
        raise ValueError(f"本地文件与样例指纹不同：{destination.name}。请移开它再重试。")

    source = urlsplit(record["url"])
    match = ARXIV_VERSION.fullmatch(source.path)
    if source.scheme != "https" or source.netloc != "arxiv.org" or match is None:
        raise ValueError(f"样例需要固定版本的 arXiv 官方链接：{destination.name}")
    request = Request(f"https://arxiv.org/pdf/{match[1]}", headers={"User-Agent": "ResearchMate-course-demo/1.0"})
    with urlopen(request, timeout=45) as response:
        content = response.read()
    if not content.startswith(b"%PDF-") or sha256(content).hexdigest() != expected:
        raise ValueError(f"下载文件与样例指纹不同：{destination.name}。请核对 arXiv 版本。")

    output = destination.open("xb")
    try:
        with output:
            output.write(content)
    except OSError:
        destination.unlink(missing_ok=True)
        raise
    return f"下载并校验：{destination.name}"


def main() -> None:
    try:
        papers = json.loads(FIXTURE.read_text(encoding="utf-8"))["papers"]
        for record in papers:
            print(fetch_paper(record), flush=True)
    except (URLError, OSError, ValueError) as error:
        raise SystemExit(f"演示论文准备失败：{error}") from error


if __name__ == "__main__":
    main()
