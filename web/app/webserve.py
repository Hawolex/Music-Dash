"""Serving the frontend fast, and the checks every request passes.

Static files: index.html points at /static/v/<version>/..., where <version> is a
hash of the static files' contents, worked out at start. A new image gives new
URLs, so the browser may keep these files for a year without asking again
("immutable"). index.html also lists every module app.js imports, directly or
through others (modulepreload), so a first visit fetches them all at once
instead of one level of imports per round trip; pages loaded with import() stay
out, they are fetched when opened. Text files (JS, CSS, SVG, JSON) are read once into memory together
with a gzipped copy. The plain /static/... URLs keep working (revalidated on every
load) for the few places that use them, such as the pop-out player.

WebGate is one plain ASGI middleware instead of several BaseHTTPMiddleware layers
(each of those wraps every response, audio streams included, in an extra task and
queue). In order: refuse oversized bodies, require a session for /api, add the
security headers, and gzip JSON/XML/text answers that come in one piece.
"""
import gzip
import hashlib
import mimetypes
import posixpath
import re
from dataclasses import dataclass
from pathlib import Path

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response

from . import auth
from .config import STATIC_DIR

# /api paths that work without a session.
PUBLIC_API = ("/api/auth/", "/api/health")
# The largest JSON call carries an iPod's iTunesDB and ArtworkDB in base64.
MAX_JSON_BODY = 200 * 1024 * 1024
# Uploads that read their body in chunks and enforce their own, larger caps.
STREAMED_UPLOADS = ("/api/import/upload", "/api/ipod/upload", "/api/cover/upload")

# Kept in memory, with a gzipped copy: small text files the page loads.
TEXT_TYPES = ("text/", "application/javascript", "application/json", "application/manifest+json", "image/svg+xml")
# Answers worth gzipping (never audio, pictures or fonts: those are compressed already,
# and audio is served in ranges).
COMPRESSIBLE = ("application/json", "application/xml", "text/", "application/javascript", "image/svg+xml")
MIN_GZIP = 1024
IMMUTABLE = "public, max-age=31536000, immutable"

CSP = ("default-src 'self'; img-src 'self' data: blob:; media-src 'self'; "
       "style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'")

mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("text/javascript", ".js")


@dataclass
class Asset:
    """One static file: where it is, its type and ETag, and for text files the bytes."""
    path: Path
    media_type: str
    etag: str
    body: bytes | None = None
    gzipped: bytes | None = None


def _load(root: Path) -> tuple[str, dict[str, Asset]]:
    """(version, assets by path relative to root) for every file under root."""
    assets: dict[str, Asset] = {}
    whole = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = path.relative_to(root).as_posix()
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        whole.update(rel.encode() + b"\0" + digest.encode())
        media = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        asset = Asset(path, media, f'"{digest[:16]}"')
        if media.startswith(TEXT_TYPES):
            asset.body = data
            packed = gzip.compress(data, 9, mtime=0)
            asset.gzipped = packed if len(packed) < len(data) else None
        assets[rel] = asset
    return whole.hexdigest()[:12], assets


VERSION, ASSETS = _load(STATIC_DIR)
PREFIX = f"/static/v/{VERSION}/"


# `import … from "./x.js"`, `export … from "./x.js"` and `import "./x.js"` at the start
# of a statement (not import(), which loads a page only when it is opened).
STATIC_IMPORT = re.compile(
    r"""(?:^|[;\n])[ \t]*(?:import|export)\b[^;"'`()]*?\bfrom[ \t]*["']([^"']+)["']"""
    r"""|(?:^|[;\n])[ \t]*import[ \t]*["']([^"']+)["']""")


def module_graph(entry: str) -> list[str]:
    """`entry` and every module it imports, directly or through others, nearest first
    (paths relative to the static folder; only files found at start)."""
    order, todo, seen = [], [entry], {entry}
    while todo:
        rel = todo.pop(0)
        asset = ASSETS.get(rel)
        if asset is None or asset.body is None:
            continue
        order.append(rel)
        for match in STATIC_IMPORT.finditer(asset.body.decode("utf-8")):
            spec = match.group(1) or match.group(2)
            if not spec.startswith("."):
                continue
            dep = posixpath.normpath(posixpath.join(posixpath.dirname(rel), spec))
            if dep not in seen:
                seen.add(dep)
                todo.append(dep)
    return order


def _index() -> bytes:
    """index.html with every /static/ URL in it pointing at this version, and a
    modulepreload link for each module app.js needs at start."""
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    script = '<script type="module" src="/static/js/app.js"></script>'
    links = "".join(f'<link rel="modulepreload" href="/static/{rel}">\n  '
                     for rel in module_graph("js/app.js")[1:])
    html = html.replace(script, links + script)
    return html.replace('"/static/', f'"{PREFIX}').encode("utf-8")


INDEX = _index()


def index_response() -> Response:
    """The page itself: always asked for again, so a new version shows up at once."""
    return Response(INDEX, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-cache"})


def static_response(request: Request, version: str, path: str) -> Response:
    """A file under /static/v/<version>/: kept for a year when the version is the current
    one (an old page asking for an old version gets today's file, revalidated). 404 for
    anything that is not one of the files found at start, so no path can leave the folder."""
    asset = ASSETS.get(path)
    if asset is None:
        return Response("Not found", status_code=404, media_type="text/plain")
    cache = IMMUTABLE if version == VERSION else "no-cache"
    headers = {"Cache-Control": cache, "ETag": asset.etag}
    if request.headers.get("if-none-match") == asset.etag:
        return Response(status_code=304, headers=headers)
    if asset.body is None:
        return FileResponse(asset.path, media_type=asset.media_type, headers=headers)
    headers["Vary"] = "Accept-Encoding"
    if asset.gzipped is not None and "gzip" in request.headers.get("accept-encoding", ""):
        headers["Content-Encoding"] = "gzip"
        return Response(asset.gzipped, media_type=asset.media_type, headers=headers)
    return Response(asset.body, media_type=asset.media_type, headers=headers)


class WebGate:
    """The checks and finishing touches every HTTP request gets, as plain ASGI."""

    def __init__(self, app):
        """Wrap the app."""
        self.app = app

    async def __call__(self, scope, receive, send):
        """Refuse what must be refused, else run the app and finish its answer in `send`."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        headers = Headers(scope=scope)
        length = headers.get("content-length", "")
        if length.isdigit() and int(length) > MAX_JSON_BODY and not path.startswith(STREAMED_UPLOADS):
            await self._finish(scope, receive, send, JSONResponse({"detail": "Request body too large."}, 413))
            return
        if path.startswith("/api/") and not path.startswith(PUBLIC_API):
            if await run_in_threadpool(auth.current_user, Request(scope)) is None:
                await self._finish(scope, receive, send, JSONResponse({"detail": "Login required."}, 401))
                return
        may_gzip = scope["method"] != "HEAD" and "gzip" in headers.get("accept-encoding", "")
        await self.app(scope, receive, _Finisher(send, path, may_gzip))

    async def _finish(self, scope, receive, send, response):
        """Send one of our own answers, with the same headers as any other."""
        await response(scope, receive, _Finisher(send, scope["path"], False))


class _Finisher:
    """`send` wrapper: adds the security headers, and gzips a one-piece text answer."""

    def __init__(self, send, path: str, may_gzip: bool):
        """Remember where the answer goes and whether the browser takes gzip."""
        self.send, self.path, self.may_gzip = send, path, may_gzip
        self.start = None          # the held http.response.start, while deciding on gzip

    async def __call__(self, message):
        """Pass the message on, holding the start of a compressible answer until its body shows."""
        if message["type"] == "http.response.start":
            headers = MutableHeaders(scope=message)
            _security_headers(headers, self.path)
            if self.may_gzip and _compressible(headers):
                self.start = message
                return
            await self.send(message)
            return
        if message["type"] == "http.response.body" and self.start is not None:
            start, self.start = self.start, None
            body = message.get("body", b"")
            if not message.get("more_body") and len(body) >= MIN_GZIP:
                body = gzip.compress(body, 5) if len(body) < 1_000_000 else await run_in_threadpool(gzip.compress, body, 5)
                headers = MutableHeaders(scope=start)
                headers["Content-Encoding"] = "gzip"
                headers["Content-Length"] = str(len(body))
                headers.add_vary_header("Accept-Encoding")
                message = {**message, "body": body}
            await self.send(start)
        await self.send(message)


def _compressible(headers: MutableHeaders) -> bool:
    """Whether an answer may be gzipped here: text-like, whole, not encoded yet."""
    if "content-encoding" in headers or "content-range" in headers:
        return False
    return headers.get("content-type", "").startswith(COMPRESSIBLE)


def _security_headers(headers: MutableHeaders, path: str) -> None:
    """No sniffing, no framing, scripts from this site only; plain /static JS and CSS revalidated."""
    headers.setdefault("X-Content-Type-Options", "nosniff")
    headers.setdefault("Referrer-Policy", "same-origin")
    if path.startswith(("/static/js/", "/static/css/")):
        headers["Cache-Control"] = "no-cache"
    headers.setdefault("Content-Security-Policy", CSP)
