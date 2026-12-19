"""Public, build-time files only. Never cache API responses or user exports."""

import gzip
import re
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from fastapi import HTTPException, Request, Response
from fastapi.responses import FileResponse

_FINGERPRINT = re.compile(r"assets/[^/]+-[\w-]{8,}\.(?:css|js|woff2|png)")
_TEXT = {".html", ".js", ".css", ".svg", ".json"}


def _gzip_allowed(header: str) -> bool:
    # An explicit gzip;q=0 wins over a wildcard.
    weights = {}
    for entry in header.lower().split(","):
        name, _, params = entry.strip().partition(";")
        try:
            q = float(params.strip().removeprefix("q=")) if params else 1.0
        except ValueError:
            q = 0
        weights[name.strip()] = q
    return 0 < weights.get("gzip", weights.get("*", 0)) <= 1


@lru_cache(maxsize=32)
def _compressed(path: Path, mtime_ns: int, size: int) -> tuple[bytes, str]:
    """Cache by file version per web process, including when the local UI is rebuilt."""
    data = gzip.compress(path.read_bytes(), compresslevel=6, mtime=0)
    return data, '"' + sha256(data).hexdigest() + '"'


def dashboard_response(request: Request, root: Path, path: str = "") -> Response:
    target = (root / path).resolve()
    if target != root and root not in target.parents:
        raise HTTPException(404)
    if not target.is_file():
        # Keep SPA navigation, but never return an HTML shell as a missing script or tool.
        if target.suffix or path.startswith(("assets/", "brand/", "media/", "badges/")):
            raise HTTPException(404)
        target = root / "index.html"
        if not target.is_file():
            raise HTTPException(503, "Dashboard build unavailable")

    static = _FINGERPRINT.fullmatch(target.relative_to(root).as_posix())
    headers = {"Cache-Control": "public, max-age=31536000, immutable" if static else "no-cache"}
    stat = target.stat()
    raw = FileResponse(target, stat_result=stat)
    etag = raw.headers["etag"]
    data = None
    if target.suffix in _TEXT and 512 <= stat.st_size <= 2 * 1024 * 1024:
        headers["Vary"] = "Accept-Encoding"
        if "range" not in request.headers and _gzip_allowed(request.headers.get("accept-encoding", "")):
            data, etag = _compressed(target, stat.st_mtime_ns, stat.st_size)
    headers["ETag"] = etag
    tags = {tag.strip().removeprefix("W/") for tag in request.headers.get("if-none-match", "").split(",")}
    if etag in tags or "*" in tags:
        return Response(status_code=304, headers=headers)
    if data is not None:
        headers.update({"Content-Encoding": "gzip", "Content-Length": str(len(data))})
        return Response(b"" if request.method == "HEAD" else data, headers=headers, media_type=raw.media_type)
    raw.headers.update(headers)
    return raw
