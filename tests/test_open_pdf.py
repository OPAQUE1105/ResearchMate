from io import BytesIO
from unittest.mock import MagicMock

import pytest
import urllib3

from literature import open_pdf


def _response(content=b"", status=200, headers=None):
    return urllib3.HTTPResponse(
        body=BytesIO(content), status=status, headers=headers or {}, preload_content=False,
    )


@pytest.fixture
def pool(monkeypatch):
    def resolve(host, *args, **kwargs):
        ip = "127.0.0.1" if host == "internal.example" else "151.101.3.42"
        return [(2, 1, 6, "", (ip, 443))]

    monkeypatch.setattr(open_pdf.socket, "getaddrinfo", resolve)
    factory = MagicMock()
    monkeypatch.setattr(open_pdf.urllib3, "HTTPSConnectionPool", factory)
    return factory.return_value.__enter__.return_value


def test_retry_second_source_and_follow_redirect(pool, monkeypatch):
    monkeypatch.setenv("OPENALEX_API_KEY", "secret")
    pool.urlopen.side_effect = [
        _response(b"<html>Login</html>"),
        _response(status=302, headers={"Location": "/pdf/1?token=abc"}),
        _response(b"%PDF-1.7 test"),
    ]
    updates = []
    result = open_pdf.download_open_pdf(("https://first.example/a", "https://second.example/b"),
                                        progress=lambda size, total: updates.append((size, total)))
    assert result == b"%PDF-1.7 test"
    assert updates == [(len(result), 0)]
    assert pool.urlopen.call_args.args[1] == "/pdf/1?token=abc"
    assert pool.urlopen.call_args.kwargs["headers"]["Host"] == "second.example"
    for request in pool.urlopen.call_args_list:
        assert "Authorization" not in request.kwargs["headers"]
        assert not request.kwargs["redirect"]


def test_redirect_to_private_address_is_blocked(pool):
    pool.urlopen.return_value = _response(status=302, headers={"Location": "https://internal.example/pdf"})
    with pytest.raises(RuntimeError, match="未能获取"):
        open_pdf.download_open_pdf(("https://first.example/a",))
    pool.urlopen.assert_called_once()


@pytest.mark.parametrize("url", ["file:///tmp/a", "http://host/path", "https://a@host/file",
                                 "https://host:8000", "https://internal.example/paper"])
def test_unsafe_urls_are_not_requested(url, pool):
    with pytest.raises(RuntimeError):
        open_pdf.download_open_pdf((url,))
    pool.urlopen.assert_not_called()


def test_invalid_or_oversized_response(pool, monkeypatch):
    monkeypatch.setattr(open_pdf, "_MAX_BYTES", 12)
    pool.urlopen.side_effect = [TimeoutError("private details"), _response(b"%PDF-1.7 too large"),
                                _response(b"%PDF-1.7", headers={"Content-Length": "1024"})]
    with pytest.raises(RuntimeError, match="未能获取") as error:
        open_pdf.download_open_pdf(("https://a.example/1", "https://a.example/2", "https://a.example/3"))
    assert "private details" not in str(error.value)
