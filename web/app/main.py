"""Crate (Music Dash web): a browser for the music library catalogue in Postgres.

Wires the routers together and serves the single-page frontend from /static.
Everything under /api needs a login (auth.py) except the login endpoints and
the health check; "/" and /static are public so the page can show its own
login screen. Run with: uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
import logging
import os
from contextlib import asynccontextmanager

from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from psycopg import DataError
from psycopg.errors import UntranslatableCharacter
from fastapi.staticfiles import StaticFiles

from . import (coverfetch, covers, dupes, favorites, importing, indexer, ipodartwork, ipodsync, library, search, sorting,
               sqlconsole, stats, stream)
from .config import STATIC_DIR
from .subsonic.respond import ERR_GENERIC, error as subsonic_error
from .db import close_pool, fetch_one, open_pool, wait_for_schema
from . import auth, devices, importupload, ipodplaylistimport, ipodqueue, ipodrepair, oidc, playlistimport, playlists, plays, ratings, usersapi
from . import playlistshare, smartlists, smartrules
from . import podcasts, podcastsapi, podcastshare
from . import locate
from . import appaccess, logredact, lyricsapi, settingsapi, setup, subsonic, webserve
from . import libcache, updatecheck

# uvicorn configures only its own loggers; without this the app's INFO lines
# (iPod sync, imports, ratings) never reach the container log.
logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("musicweb")
# Subsonic logins (t, s, p) and the OIDC code never reach the access log (logredact.py).
logredact.install()

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Start-up and shutdown of the app.

    On start: warn about data folders the app cannot write to, open the DB pool,
    wait until the indexer has brought the database to the schema this version needs, give the first admin its MD_ADMIN_PASSWORD if it
    has none and drop expired sessions (both skipped with a warning when the DB
    is not ready), start the podcast refresher and the update checker, and work out
    the library answers every visitor needs (libcache.prime). On shutdown: stop them and close
    the pool.
    """
    settingsapi.warn_unwritable()
    open_pool()
    wait_for_schema()
    try:
        auth.bootstrap_admin()
        setup.log_hint()
        auth.purge_sessions()
    except Exception as e:  # noqa: BLE001 - the site must still come up (and report) when the DB is late
        log.warning("auth bootstrap skipped: %s", e)
    podcasts.refresher.start()
    updatecheck.checker.start()
    smartrules.refresher.start()
    # This worker's own memory starts empty: work out what every visitor needs now.
    libcache.prime(stats.summary, stats.stats, search.facets,
                   lambda: stats.albums("artist", 2000, "", False))
    yield
    smartrules.refresher.stop()
    updatecheck.checker.stop()
    podcasts.refresher.stop()
    close_pool()


# The API description sits under /api, so it needs a login like everything else.
# The API docs live under /api, behind the login. FastAPI's OAuth helper page for them
# (/docs/oauth2-redirect, outside /api and so open to anyone) is not used: off.
app = FastAPI(title="musicweb", docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None,
              swagger_ui_oauth2_redirect_url=None, lifespan=lifespan)

for module in (search, library, covers, coverfetch, stream, stats, dupes, favorites, sorting, importing, ipodsync, ipodartwork,
               sqlconsole, indexer):
    app.include_router(module.router)
app.include_router(playlists.router)
app.include_router(playlistshare.router)
app.include_router(smartlists.router)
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
app.include_router(plays.router)
app.include_router(playlistimport.router)
app.include_router(importupload.router)
app.include_router(locate.router)
app.include_router(appaccess.router)
app.include_router(subsonic.router)
app.include_router(lyricsapi.router)
app.include_router(setup.router)
app.include_router(settingsapi.router)
app.include_router(updatecheck.router)


@app.exception_handler(DataError)
async def nul_in_text(request: Request, exc: DataError):
    """A NUL character sent in a search, name or field: Postgres refuses it in text,
    which would otherwise be a 500 (in jsonb it reads as the escape \\u0000). Other
    data errors go on as before (a 500, logged)."""
    if "NUL" in str(exc) or (isinstance(exc, UntranslatableCharacter) and "escape" in str(exc)):
        message = "Text cannot contain a NUL character."
        if request.url.path.startswith("/rest/"):   # music apps read a Subsonic error, not an HTTP one
            return subsonic_error(ERR_GENERIC, message, request.query_params)
        return JSONResponse({"detail": message}, status_code=400)
    raise exc


@app.api_route("/api/health", methods=["GET", "HEAD"])
def health():
    """Health check, open without a login (HEAD too, for uptime monitors): answers
    when the database can be queried (an error response otherwise). Tells nothing
    about the library, and costs no scan."""
    fetch_one("SELECT 1")
    return {"ok": True}


@app.get("/static/v/{version}/{path:path}", include_in_schema=False)
def versioned_static(request: Request, version: str, path: str):
    """The frontend's files under this version's URL, kept by the browser for a year."""
    return webserve.static_response(request, version, path)


# Plain /static/... (pop-out player, pictures named in the JS), revalidated on each load.
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
def index():
    """The single-page frontend (index.html), revalidated by the browser on every load."""
    return webserve.index_response()


# Paths that are never a page of the app: an unknown one there is a plain 404.
NOT_PAGES = ("api/", "rest/", "static/")


@app.api_route("/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
def other_paths(request: Request, path: str):
    """A path no route has (registered last, so it only sees those). A browser asking
    for a page, such as /artists or an old bookmark, is sent to the app with the path
    as its address, where the router shows that page or "Page not found". Anything
    else gets the usual 404. The target always starts with "/#/", so it stays on
    this site whatever the path says."""
    wants_page = "text/html" in request.headers.get("accept", "")
    if request.method in ("GET", "HEAD") and wants_page and not path.startswith(NOT_PAGES):
        return RedirectResponse("/#/" + quote(path, safe="/"), status_code=302)
    raise HTTPException(404, "Not Found")


# One plain ASGI layer for the session check, size limit, headers and gzip (webserve.py).
app.add_middleware(webserve.WebGate)
