"""Media serving: single byte ranges for videos, and nothing outside MEDIA_ROOT."""

from pathlib import Path

import pytest
from django.core.exceptions import SuspiciousFileOperation
from django.http import Http404, HttpResponse, HttpResponseBase, StreamingHttpResponse
from django.test import RequestFactory

import config.urls
from config.media import serve_media

CONTENT = bytes(range(256)) * 4  # 1024 bytes, each position recognisable


def _get(
    tmp_path: Path, path: str = "clip.mp4", range_header: str | None = None
) -> HttpResponseBase:
    """Serve `path` from a temporary media root holding clip.mp4, with an optional Range header."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "clip.mp4").write_bytes(CONTENT)
    headers = {"Range": range_header} if range_header else {}
    request = RequestFactory().get(f"/media/{path}", headers=headers)
    return serve_media(request, path, document_root=tmp_path)


def _body(response: HttpResponseBase) -> bytes:
    """Return the whole body of a plain or streaming response, closing the file it reads."""
    # response.close() would also fire request_finished, which touches the database.
    try:
        assert isinstance(response, (HttpResponse, StreamingHttpResponse))
        return response.getvalue()
    finally:
        file_to_stream = getattr(response, "file_to_stream", None)
        if file_to_stream is not None:
            file_to_stream.close()


def test_full_request_announces_range_support(tmp_path: Path) -> None:
    """Without a Range header the whole file comes back, advertising byte ranges."""
    response = _get(tmp_path)

    assert response.status_code == 200
    assert response["Accept-Ranges"] == "bytes"
    assert _body(response) == CONTENT


@pytest.mark.parametrize(
    ("header", "start", "end"), [("bytes=100-199", 100, 199), ("bytes=-24", 1000, 1023)]
)
def test_single_range_gets_206_with_exact_bytes(
    tmp_path: Path, header: str, start: int, end: int
) -> None:
    """A single byte range returns 206 with the right slice, Content-Range and length."""
    response = _get(tmp_path, range_header=header)

    assert response.status_code == 206
    assert response["Content-Range"] == f"bytes {start}-{end}/1024"
    assert response["Content-Length"] == str(end - start + 1)
    assert response["Content-Type"] == "video/mp4"
    assert _body(response) == CONTENT[start : end + 1]


def test_unsatisfiable_range_gets_416(tmp_path: Path) -> None:
    """A range past the end of the file is refused with 416 and the file size."""
    response = _get(tmp_path, range_header="bytes=2000-3000")

    assert response.status_code == 416
    assert response["Content-Range"] == "bytes */1024"


@pytest.mark.parametrize("path", ["../secret.txt", "/etc/passwd", "sub/../../secret.txt"])
def test_paths_outside_the_root_are_refused(tmp_path: Path, path: str) -> None:
    """Traversal attempts never serve a file outside the media root, with or without a range."""
    (tmp_path / "secret.txt").write_text("secret")

    for range_header in (None, "bytes=0-1"):
        with pytest.raises((Http404, SuspiciousFileOperation)):
            _get(tmp_path / "root", path=path, range_header=range_header)


def test_media_is_not_routed_without_debug() -> None:
    """With DEBUG off (production), Django serves no media route: the proxy does."""
    routes = [str(pattern.pattern) for pattern in config.urls.urlpatterns]

    assert not any("media" in route for route in routes)
