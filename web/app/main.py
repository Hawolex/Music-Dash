"""Crate (Music Dash web): a browser for the music library catalogue in Postgres.

Wires the routers together and serves the single-page frontend from /static.
Everything under /api needs a login (auth.py) except the login endpoints and
the health check; "/" and /static are public so the page can show its own
login screen. Run with: uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
import logging
import mimetypes
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import (coverfetch, covers, dupes, favorites, importing, indexer, ipodartwork, ipodsync, library, search, sorting,
               sqlconsole, stats, stream)
from .config import ALLOW_DELETE, ALLOW_SORT, MUSIC_ROOT, STATIC_DIR, library_writable
from .db import close_pool, fetch_one, open_pool
from . import auth, devices, importupload, ipodplaylistimport, ipodqueue, ipodrepair, oidc, playlistimport, playlists, ratings, usersapi
from . import podcasts, podcastsapi, podcastshare
from . import locate
from . import appaccess, lyricsapi, subsonic

# uvicorn configures only its own loggers; without this the app's INFO lines
# (iPod sync, imports, ratings) never reach the container log.
logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("musicweb")

# /api paths that work without a session.
PUBLIC_API = ("/api/auth/", "/api/health")

# The largest JSON call carries an iPod's iTunesDB and ArtworkDB in base64.
MAX_JSON_BODY = 200 * 1024 * 1024
# Uploads that read their body in chunks and enforce their own, larger caps.
STREAMED_UPLOADS = ("/api/import/upload", "/api/ipod/upload", "/api/cover/upload")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Start-up and shutdown of the app.

    On start: warn when changing the library is switched on but the music
    folder is read-only, open the DB pool, give 'admin' its first password if it
    has none and drop expired sessions (both skipped with a warning when the DB
    is not ready), and start the podcast refresher. On shutdown: stop the refresher and close
    the pool.
    """
    if (ALLOW_DELETE or ALLOW_SORT) and not library_writable():
        log.warning("ALLOW_DELETE/ALLOW_SORT is set but %s is not writable: Duplicates delete, Sort, Import and uploads "
                    "stay off until WEB_MUSIC_MODE=rw is set (and PUID/PGID may write there)", MUSIC_ROOT)
    open_pool()
    try:
        auth.bootstrap_admin()
        auth.purge_sessions()
    except Exception as e:  # noqa: BLE001 - the site must still come up (and report) when the DB is late
        log.warning("auth bootstrap skipped: %s", e)
    podcasts.refresher.start()
    yield
    podcasts.refresher.stop()
    close_pool()


# The API description sits under /api, so it needs a login like everything else.
app = FastAPI(title="musicweb", docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None, lifespan=lifespan)

for module in (search, library, covers, coverfetch, stream, stats, dupes, favorites, sorting, importing, ipodsync, ipodartwork,
               sqlconsole, indexer):
    app.include_router(module.router)
app.include_router(playlists.router)
app.include_router(ipodplaylistimport.router)
app.include_router(ipodrepair.router)
app.include_router(devices.router)
app.include_router(ipodqueue.router)
app.include_router(podcastsapi.router)
app.include_router(podcastshare.router)
app.include_router(auth.router)
app.include_router(oidc.router)
app.include_router(usersapi.router)
app.include_router(ratings.router)
app.include_router(playlistimport.router)
app.include_router(importupload.router)
app.include_router(locate.router)
app.include_router(appaccess.router)
app.include_router(subsonic.router)
app.include_router(lyricsapi.router)


@app.middleware("http")
async def login_required(request, call_next):
    """Every /api call carries a session cookie, or gets 401 (see auth.py)."""
    path = request.url.path
    if path.startswith("/api/") and not path.startswith(PUBLIC_API):
        if await run_in_threadpool(auth.current_user, request) is None:
            return JSONResponse({"detail": "Login required."}, status_code=401)
    return await call_next(request)


@app.middleware("http")
async def body_limit(request, call_next):
    """Refuse an oversized request by its Content-Length, before anything reads it into memory."""
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > MAX_JSON_BODY and not request.url.path.startswith(STREAMED_UPLOADS):
        return JSONResponse({"detail": "Request body too large."}, status_code=413)
    return await call_next(request)


@app.middleware("http")
async def security_headers(request, call_next):
    """Headers on every response: no sniffing, no framing, scripts from this site only."""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    # App code changes on every deploy: let the browser revalidate (a cheap 304)
    # instead of guessing a lifetime, so new pages show up without a hard refresh.
    if request.url.path.startswith(("/static/js/", "/static/css/")):
        response.headers["Cache-Control"] = "no-cache"
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data: blob:; media-src 'self'; "
        "style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'",
    )
    return response


@app.get("/api/health")
def health():
    """Health check, open without a login: answers when the database can be queried,
    with the number of tracks in the catalogue (an error response otherwise)."""
    row = fetch_one("SELECT count(*) AS tracks FROM tracks")
    return {"ok": True, "tracks": row["tracks"]}


# The web app manifest (installable on phones) must be served with its own type.
mimetypes.add_type("application/manifest+json", ".webmanifest")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
def index():
    """The single-page frontend (index.html), revalidated by the browser on every load."""
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})
