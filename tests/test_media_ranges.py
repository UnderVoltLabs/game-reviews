import importlib
import os
from pathlib import Path

import pytest
from django.core.exceptions import SuspiciousFileOperation
from django.http import Http404, HttpResponseBase
from django.test import RequestFactory, override_settings
from django.urls import resolve
from django.utils.http import http_date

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
        if getattr(response, "streaming", False):
            return b"".join(response.streaming_content)  # type: ignore[attr-defined]
        return response.content  # type: ignore[attr-defined]
    finally:
        file_to_stream = getattr(response, "file_to_stream", None)
        if file_to_stream is not None:
            file_to_stream.close()


def test_full_request_announces_range_support(tmp_path: Path) -> None:
    """Without a Range header the whole file comes back, advertising byte ranges."""
    response = _get(tmp_path)

    assert response.status_code == 200
    assert response["Accept-Ranges"] == "bytes"
    assert response["Content-Type"] == "video/mp4"
    assert _body(response) == CONTENT


@pytest.mark.parametrize(
    ("header", "start", "end"),
    [
        ("bytes=0-1", 0, 1),
        ("bytes=100-199", 100, 199),
        ("bytes=1000-", 1000, 1023),
        ("bytes=-24", 1000, 1023),
        ("bytes=1000-5000", 1000, 1023),
        ("bytes=-5000", 0, 1023),
    ],
)
def test_single_range_gets_206_with_exact_bytes(
    tmp_path: Path, header: str, start: int, end: int
) -> None:
    """A single byte range returns 206 with the right slice, Content-Range and length."""
    response = _get(tmp_path, range_header=header)

    assert response.status_code == 206
    assert response["Content-Range"] == f"bytes {start}-{end}/1024"
    assert response["Content-Length"] == str(end - start + 1)
    assert response["Accept-Ranges"] == "bytes"
    assert response["Content-Type"] == "video/mp4"
    assert _body(response) == CONTENT[start : end + 1]


@pytest.mark.parametrize("header", ["bytes=1024-", "bytes=2000-3000", "bytes=10-5", "bytes=-0"])
def test_unsatisfiable_range_gets_416(tmp_path: Path, header: str) -> None:
    """A range outside the file is refused with 416 and the file size."""
    response = _get(tmp_path, range_header=header)

    assert response.status_code == 416
    assert response["Content-Range"] == "bytes */1024"


@pytest.mark.parametrize("header", ["bytes=0-1,5-6", "items=0-1", "bytes=-", "nonsense"])
def test_unsupported_range_falls_back_to_the_whole_file(tmp_path: Path, header: str) -> None:
    """Several ranges, other units or garbage are answered with the whole file (200)."""
    response = _get(tmp_path, range_header=header)

    assert response.status_code == 200
    assert _body(response) == CONTENT


@pytest.mark.parametrize("range_header", [None, "bytes=0-1"])
@pytest.mark.parametrize("path", ["../secret.txt", "missing.mp4", "/etc/passwd", "sub/../../x"])
def test_paths_outside_the_root_or_missing_are_404(
    tmp_path: Path, path: str, range_header: str | None
) -> None:
    """Traversal attempts are refused (Django answers 400) and missing files are 404."""
    (tmp_path / "secret.txt").write_text("secret")

    with pytest.raises((Http404, SuspiciousFileOperation)):
        _get(tmp_path / "root", path=path, range_header=range_header)


def test_a_directory_is_not_served(tmp_path: Path) -> None:
    """A Range request on a directory is a 404, not a crash."""
    (tmp_path / "games").mkdir()

    with pytest.raises(Http404):
        _get(tmp_path, path="games", range_header="bytes=0-1")


@pytest.mark.parametrize("header", ["bytes=-5", "bytes=0-", "bytes=0-0"])
def test_any_range_on_an_empty_file_gets_416(tmp_path: Path, header: str) -> None:
    """An empty file has no byte to serve, so every single range is unsatisfiable."""
    (tmp_path / "empty.mp4").write_bytes(b"")
    request = RequestFactory().get("/media/empty.mp4", headers={"Range": header})

    response = serve_media(request, "empty.mp4", document_root=tmp_path)

    assert response.status_code == 416
    assert response["Content-Range"] == "bytes */0"


def _mtime_header(tmp_path: Path) -> str:
    """Write clip.mp4 with a fixed mtime and return it as an HTTP date."""
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(CONTENT)
    os.utime(clip, (1_700_000_000, 1_700_000_000))
    return http_date(1_700_000_000)


def _ranged(tmp_path: Path, method: str = "GET", **headers: str) -> HttpResponseBase:
    """Send a request for clip.mp4 with the given method and headers, without rewriting it."""
    request = RequestFactory().generic(method, "/media/clip.mp4", headers=headers)
    return serve_media(request, "clip.mp4", document_root=tmp_path)


def test_partial_content_carries_last_modified(tmp_path: Path) -> None:
    """A 206 carries Last-Modified, so the browser can revalidate its cached ranges."""
    last_modified = _mtime_header(tmp_path)

    response = _ranged(tmp_path, Range="bytes=0-9")

    assert response.status_code == 206
    assert response["Last-Modified"] == last_modified
    _body(response)


def test_fresh_if_modified_since_with_a_range_gets_304(tmp_path: Path) -> None:
    """A cached copy that is still fresh gets 304, even when the request names a range."""
    last_modified = _mtime_header(tmp_path)

    response = _ranged(tmp_path, Range="bytes=0-9", **{"If-Modified-Since": last_modified})

    assert response.status_code == 304


def test_old_if_modified_since_with_a_range_gets_206(tmp_path: Path) -> None:
    """A stale cached copy gets the requested range."""
    _mtime_header(tmp_path)

    response = _ranged(
        tmp_path, Range="bytes=0-9", **{"If-Modified-Since": http_date(1_600_000_000)}
    )

    assert response.status_code == 206
    assert _body(response) == CONTENT[:10]


def test_matching_if_range_gets_the_range(tmp_path: Path) -> None:
    """If-Range with the current Last-Modified keeps the range."""
    last_modified = _mtime_header(tmp_path)

    response = _ranged(tmp_path, Range="bytes=10-19", **{"If-Range": last_modified})

    assert response.status_code == 206
    assert _body(response) == CONTENT[10:20]


@pytest.mark.parametrize("validator", [http_date(1_600_000_000), '"some-etag"'])
def test_stale_if_range_gets_the_whole_file(tmp_path: Path, validator: str) -> None:
    """If-Range with another validator means the cached part is stale: the whole file, 200."""
    _mtime_header(tmp_path)

    response = _ranged(tmp_path, Range="bytes=10-19", **{"If-Range": validator})

    assert response.status_code == 200
    assert _body(response) == CONTENT


@pytest.mark.parametrize("method", ["HEAD", "POST"])
def test_range_is_ignored_outside_get(tmp_path: Path, method: str) -> None:
    """Range only applies to GET; other methods get Django's own answer, never a 206."""
    _mtime_header(tmp_path)

    response = _ranged(tmp_path, method=method, Range="bytes=0-9")

    assert response.status_code != 206
    _body(response)


def test_debug_routes_media_through_serve_media() -> None:
    """With DEBUG on, /media/... resolves to serve_media with MEDIA_ROOT as its root."""
    try:
        with override_settings(DEBUG=True):
            urls = importlib.reload(config.urls)
            match = resolve("/media/games/media/clip.mp4", urlconf=urls)
    finally:
        importlib.reload(config.urls)

    assert match.func is serve_media
    assert match.kwargs["path"] == "games/media/clip.mp4"
    assert "document_root" in match.kwargs


def test_media_is_not_routed_without_debug() -> None:
    """With DEBUG off (the test default), no media route exists."""
    routes = [str(pattern.pattern) for pattern in config.urls.urlpatterns]

    assert not any("media" in route for route in routes)
