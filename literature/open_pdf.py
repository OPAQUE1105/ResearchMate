"""仅在用户点击后，从 OpenAlex 标记的开放来源获取 PDF。"""

from collections.abc import Callable
from ipaddress import ip_address
import socket
from time import monotonic
from urllib.parse import urljoin, urlsplit

import urllib3


_MAX_BYTES = 50 * 1024 * 1024
_Progress = Callable[[int, int], None]


def is_pdf_link(url: object) -> bool:
    """只接受 HTTPS 直链的格式。检索时不访问论文站点。"""
    if not isinstance(url, str) or "\\" in url or any(c.isspace() for c in url):
        return False
    try:
        parts = urlsplit(url)
        return (parts.scheme == "https" and bool(parts.hostname)
                and parts.username is None and parts.port in (None, 443))
    except ValueError:
        return False


def _public_address(host: str) -> str:
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    for _, _, _, _, endpoint in sorted(addresses, key=lambda entry: entry[0]):
        address = ip_address(endpoint[0])
        if address.is_global and not address.is_multicast and not address.is_reserved:
            return str(address)
    raise ValueError("下载地址不是公网地址。")


def _read_pdf(response, deadline: float, progress: _Progress | None) -> bytes:
    length = int(response.headers.get("Content-Length") or 0)
    if length > _MAX_BYTES:
        raise ValueError("PDF 超过 50 MB。")
    data = bytearray()
    next_update = 0
    while chunk := response.read1(64 * 1024, decode_content=False):
        if monotonic() > deadline:
            raise TimeoutError
        data.extend(chunk)
        if len(data) > _MAX_BYTES:
            raise ValueError("PDF 超过 50 MB。")
        if len(data) >= 5 and not data.startswith(b"%PDF-"):
            raise ValueError("未收到 PDF。")
        if progress and len(data) >= next_update:
            progress(len(data), length)
            next_update = len(data) + 256 * 1024
    if not data.startswith(b"%PDF-") or (length and len(data) != length):
        raise ValueError("未收到 PDF。")
    return bytes(data)


def _download(url: str, deadline: float, progress: _Progress | None) -> bytes:
    for _ in range(5):
        if not is_pdf_link(url) or monotonic() >= deadline:
            break
        parts = urlsplit(url)
        host = parts.hostname.encode("idna").decode("ascii")
        # 每次跳转都重新检查目标。连接已检查过的 IP，仍按原域名验证 TLS 证书。
        with urllib3.HTTPSConnectionPool(
            _public_address(host), server_hostname=host, assert_hostname=host,
            cert_reqs="CERT_REQUIRED", timeout=urllib3.Timeout(connect=4, read=10),
        ) as pool:
            target = (parts.path or "/") + ("?" + parts.query if parts.query else "")
            with pool.urlopen(
                "GET", target, redirect=False, retries=False, preload_content=False,
                headers={"Host": host, "Accept": "application/pdf", "Accept-Encoding": "identity"},
            ) as response:
                if response.status == 200:
                    return _read_pdf(response, deadline, progress)
                if response.status not in (301, 302, 303, 307, 308) or not response.headers.get("Location"):
                    break
                url = urljoin(url, response.headers["Location"])
    raise ValueError("无法从此来源获取 PDF。")


def download_open_pdf(urls: tuple[str, ...], *, progress: _Progress | None = None) -> bytes:
    """首选来源不可用时尝试其他开放版本，不向下载站点发送 API 密钥。"""
    deadline = monotonic() + 600
    for url in urls[:3]:
        try:
            return _download(url, deadline, progress)
        except (OSError, ValueError, urllib3.exceptions.HTTPError):
            continue
    raise RuntimeError("未能获取可用的开放 PDF。链接可能已失效、限制下载或文件超过 50 MB。")
