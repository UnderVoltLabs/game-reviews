"""Development media serving with HTTP Range support, so videos load, seek and loop in browsers."""

import mimetypes
import posixpath
import re
from collections.abc import Iterator
from pathlib import Path

from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBase,
    HttpResponseNotModified,
    StreamingHttpResponse,
)
from django.utils._os import safe_join
from django.utils.http import http_date
from django.views.static import serve, was_modified_since

# One byte range only ("bytes=START-END", "bytes=START-" or "bytes=-SUFFIX"); anything else
# (several ranges, other units) is answered with the whole file, which HTTP allows.
RANGE_PATTERN = re.compile(r"^bytes=(?P<start>\d*)-(?P<end>\d*)$")
CHUNK_SIZE = 64 * 1024


def _resolve(document_root: str | Path, path: str) -> Path:
    """Return the file under document_root for a URL path, as django.views.static.serve does."""
    relative = posixpath.normpath(path).lstrip("/")
    full_path = Path(safe_join(document_root, relative))  # raises on a path outside the root
    if not full_path.is_file():
        raise Http404("Fichier introuvable")
    return full_path


def _parse_range(header: str, size: int) -> tuple[int, int] | None:
    """Return the inclusive (start, end) of a single byte range, or None to send the whole file."""
    match = RANGE_PATTERN.match(header.strip())
    if match is None or (not match["start"] and not match["end"]):
        return None
    if size == 0:
        raise ValueError("no byte of an empty file can be served")
    if not match["start"]:  # suffix range: the last N bytes
        length = int(match["end"])
        if length == 0:
            raise ValueError("empty suffix range")
        return max(size - length, 0), size - 1
    start = int(match["start"])
    end = int(match["end"]) if match["end"] else size - 1
    if start >= size or end < start:
        raise ValueError("unsatisfiable range")
    return start, min(end, size - 1)


def _read_range(full_path: Path, start: int, length: int) -> Iterator[bytes]:
    """Yield `length` bytes of the file from `start`, in chunks."""
    with full_path.open("rb") as file:
        file.seek(start)
        remaining = length
        while remaining > 0:
            chunk = file.read(min(CHUNK_SIZE, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def _serve_whole(request: HttpRequest, path: str, document_root: str | Path) -> HttpResponseBase:
    """Serve the whole file through Django's own view, advertising byte ranges."""
    response = serve(request, path, document_root=str(document_root))
    response["Accept-Ranges"] = "bytes"
    return response


def serve_media(request: HttpRequest, path: str, document_root: str | Path) -> HttpResponseBase:
    """Serve a media file; answer a single GET Range request with 206 Partial Content."""
    range_header = request.headers.get("Range")
    # RFC 9110 §14.2: Range only applies to GET; anything else gets Django's own answer.
    if not range_header or request.method != "GET":
        return _serve_whole(request, path, document_root)
    full_path = _resolve(document_root, path)
    stat = full_path.stat()
    last_modified = http_date(stat.st_mtime)
    # A fresh cached copy needs no bytes at all, range or not (RFC 9110 §13.2.2).
    if not was_modified_since(request.headers.get("If-Modified-Since"), stat.st_mtime):
        return HttpResponseNotModified()
    # If-Range with another validator: the cached part is stale, send the whole file.
    if_range = request.headers.get("If-Range")
    if if_range is not None and if_range.strip() != last_modified:
        return _serve_whole(request, path, document_root)
    try:
        byte_range = _parse_range(range_header, stat.st_size)
    except ValueError:
        refused = HttpResponse(status=416)
        refused["Content-Range"] = f"bytes */{stat.st_size}"
        return refused
    if byte_range is None:
        return _serve_whole(request, path, document_root)
    start, end = byte_range
    length = end - start + 1
    content_type, encoding = mimetypes.guess_type(str(full_path))
    response = StreamingHttpResponse(
        _read_range(full_path, start, length),
        status=206,
        content_type=content_type or "application/octet-stream",
    )
    if encoding:
        response["Content-Encoding"] = encoding
    response["Content-Length"] = str(length)
    response["Content-Range"] = f"bytes {start}-{end}/{stat.st_size}"
    response["Accept-Ranges"] = "bytes"
    response["Last-Modified"] = last_modified
    return response
