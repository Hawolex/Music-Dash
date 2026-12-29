"""iPod cover art API: the browser holds the iPod, this server makes the artwork.

  POST /api/ipod/artwork              iTunesDB + ArtworkDB + .ithmb sizes ->
                                      new signed iTunesDB, new ArtworkDB, and the
                                      bytes to append to each .ithmb file
  GET  /api/ipod/artwork/chunk/{tok}  one of those appends (binary, fetched once)

The browser appends every chunk at the offset it was given (= the file's size
it sent), then writes the ArtworkDB, then the iTunesDB. Thumbnail bytes are
kept in files under CACHE_DIR (the app runs several workers) for an hour.
One call makes at most MAX_NEW_IMAGES images; `remaining` > 0 means call again
with the files as they are after this round.

Cover sources: library tracks use the same lookup as /api/cover?track= (folder
image, embedded art, album art); podcast episodes the podcast's cover. iPod
tracks are matched to library files by a path hint from the sync, else by
artist + title (the same key the sync uses to skip songs already on the iPod).
Format and layout code: ipod/artworkdb.py, ipod/thumbs.py, ipod/artwork.py.
"""
from __future__ import annotations

import base64
import logging
import re
import secrets
import struct
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from . import covers, podcasts
from .config import CACHE_DIR
from .db import fetch_all
from .ipod import hash58
from .ipod.artwork import ITHMB_NAME, add_artwork, lacking
from .ipod.artworkdb import ArtworkDB
from .ipod.itunesdb import ALBUM, ARTIST, MEDIA_PODCAST, PODCAST_RSS, TITLE, Track
from .ipodsync import _decode, _own_guid, _parse
from .names import song_key
from .paths import safe_path
from .guards import json_only

router = APIRouter()
log = logging.getLogger("musicweb.ipod")

CHUNK_DIR = CACHE_DIR / "ipod-art"
CHUNK_TTL_S = 3600
MAX_NEW_IMAGES = 40          # ~280 KB of thumbnails per image: about 11 MB per round
SOURCE_SIZE = 640            # cover size asked from covers.py (largest iPod format is 320)
TOKEN = re.compile(r"^[0-9a-f]{32}$")


class Hint(BaseModel):
    """What the sync knows about a track it just added."""
    id: int
    path: str | None = Field(default=None, max_length=4096)
    episode_id: int | None = None


class ArtworkRequest(BaseModel):
    """Body of POST /api/ipod/artwork: the iTunesDB, the iPod's GUID, its ArtworkDB
    (when it has one), the size of each .ithmb file, and which tracks to do."""
    db: str = Field(min_length=8)
    guid: str = Field(min_length=16, max_length=32)
    artworkdb: str | None = None
    ithmb_sizes: dict[str, int] = Field(default_factory=dict)
    only: list[int] | None = Field(default=None, max_length=20000)   # track ids; None = every track
    hints: list[Hint] = Field(default_factory=list, max_length=5000)


# --------------------------------------------------------------------------- cover sources

def _library_paths(tracks: list[Track], hints: dict[int, str]) -> dict[int, str]:
    """iPod track id -> library path, by hint or by artist + title (album breaks ties)."""
    out = {tid: p for tid, p in hints.items()}
    rest = [t for t in tracks if t.id not in out and not t.mediatype & MEDIA_PODCAST and t.text(TITLE)]
    if not rest:
        return out
    titles = sorted({t.text(TITLE).strip().lower() for t in rest})
    rows = fetch_all("SELECT path, artist, primary_artist, album, title FROM tracks WHERE lower(title) = ANY(%(t)s)",
                     {"t": titles})
    by_key: dict[str, list[dict]] = {}
    for r in rows:
        for artist in {r["artist"], r["primary_artist"]}:
            by_key.setdefault(song_key(artist, r["title"]), []).append(r)
    for t in rest:
        found = by_key.get(song_key(t.text(ARTIST), t.text(TITLE)))
        if found:
            album = (t.text(ALBUM) or "").strip().lower()
            best = next((r for r in found if (r["album"] or "").strip().lower() == album), found[0])
            out[t.id] = best["path"]
    return out


def _podcast_ids(tracks: list[Track], episode_hints: dict[int, int]) -> dict[int, int]:
    """iPod track id -> Music Dash podcast id (by episode hint, else by feed URL)."""
    out: dict[int, int] = {}
    pods = [t for t in tracks if t.mediatype & MEDIA_PODCAST]
    if not pods:
        return out
    eps = [e for e in episode_hints.values()]
    ep_rows = fetch_all("SELECT id, podcast_id FROM episodes WHERE id = ANY(%(e)s)", {"e": eps}) if eps else []
    ep_pod = {r["id"]: r["podcast_id"] for r in ep_rows}
    feeds = sorted({t.text(PODCAST_RSS) for t in pods if t.text(PODCAST_RSS)})
    rows = fetch_all("SELECT id, feed_url FROM podcasts WHERE feed_url = ANY(%(f)s)", {"f": feeds}) if feeds else []
    by_feed = {r["feed_url"]: r["id"] for r in rows}
    for t in pods:
        pid = ep_pod.get(episode_hints.get(t.id)) or by_feed.get(t.text(PODCAST_RSS))
        if pid:
            out[t.id] = pid
    return out


def _source_reader(paths: dict[int, str], pods: dict[int, int]):
    """Callable: iPod track -> cover bytes (or None)."""
    def source(t: Track) -> bytes | None:
        """Cover bytes for one iPod track: its podcast's cover, else the cover of
        its library file; None when there is none or it cannot be read."""
        try:
            if t.id in pods:
                file = podcasts.cover_path(pods[t.id])
                return file.read_bytes() if file.is_file() else None
            rel = paths.get(t.id)
            if not rel:
                return None
            return covers.track_cover(rel, safe_path(rel), SOURCE_SIZE)
        except Exception as exc:     # a missing file or odd tag must not stop the run
            log.info("no iPod cover for track %s: %s", t.id, exc)
            return None
    return source


# --------------------------------------------------------------------------- chunks

def _prune_chunks() -> None:
    """Delete stored chunks older than CHUNK_TTL_S (the ones the browser never fetched)."""
    cutoff = time.time() - CHUNK_TTL_S
    for f in CHUNK_DIR.glob("*.bin"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink()
        except OSError:
            pass


def _store_chunk(data: bytes) -> str:
    """Save the bytes of one .ithmb append in CHUNK_DIR; returns the random token
    the browser fetches them with (/api/ipod/artwork/chunk/{token})."""
    CHUNK_DIR.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(16)
    tmp = CHUNK_DIR / f"{token}.tmp"
    tmp.write_bytes(data)
    tmp.replace(CHUNK_DIR / f"{token}.bin")
    return token


@router.get("/api/ipod/artwork/chunk/{token}")
def chunk(token: str):
    """Thumbnail bytes for one .ithmb append; deleted once sent."""
    if not TOKEN.match(token):
        raise HTTPException(400, "Bad token.")
    path = CHUNK_DIR / f"{token}.bin"
    if not path.is_file():
        raise HTTPException(404, "This artwork chunk has expired. Run the cover step again.")
    return FileResponse(path, media_type="application/octet-stream", headers={"Cache-Control": "no-store"},
                        background=BackgroundTask(lambda: Path(path).unlink(missing_ok=True)))


# --------------------------------------------------------------------------- main call

@router.post("/api/ipod/artwork")
def artwork(req: ArtworkRequest, request: Request):
    """Add cover art for tracks that lack it; returns the files the browser must write."""
    json_only(request)
    guid = _own_guid(req.guid, request)
    db = _parse(_decode(req.db, "db"))
    for name, size in req.ithmb_sizes.items():
        if not ITHMB_NAME.match(name) or size < 0:
            raise HTTPException(400, f"Bad .ithmb entry: {name}")
    art_raw = _decode(req.artworkdb, "artworkdb") if req.artworkdb else None
    try:
        art = ArtworkDB(art_raw)
    except (ValueError, IndexError, struct.error) as exc:
        # Unreadable file: start a new one. Tracks lose their old links and get new
        # images; the .ithmb files are only appended to, so nothing is overwritten.
        log.warning("could not parse ArtworkDB, starting a new one: %s", exc)
        art = ArtworkDB()
    only = set(req.only) if req.only is not None else None
    wanted = lacking(db, art, only)
    path_hints = {h.id: h.path for h in req.hints if h.path}
    ep_hints = {h.id: h.episode_id for h in req.hints if h.episode_id}
    source = _source_reader(_library_paths(wanted, path_hints), _podcast_ids(wanted, ep_hints))

    res = add_artwork(db, art, req.ithmb_sizes, wanted, source, MAX_NEW_IMAGES)
    out = bytearray(db.to_bytes())
    hash58.sign(out, guid)
    _prune_chunks()
    appends = [{"file": a.file, "offset": a.offset, "size": len(a.data), "token": _store_chunk(bytes(a.data))}
               for a in res.appends]
    log.info("iPod artwork: %d images, %d tracks linked, %d without cover, %d left",
             res.images, res.linked, res.no_cover, res.remaining)
    return {"db": base64.b64encode(bytes(out)).decode(), "artworkdb": base64.b64encode(art.to_bytes()).decode(),
            "appends": appends, "images": res.images, "linked": res.linked + res.relinked,
            "no_cover": res.no_cover, "remaining": res.remaining, "pruned": res.pruned,
            "stale": res.stale}
