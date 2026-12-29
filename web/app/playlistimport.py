"""Playlist import from an M3U / M3U8 file.

POST /api/playlists/import  {name, text}  ->  {id, name, added, unknown: [first 50], unknown_total}

Each entry is matched to a library track: first by path (the file's own path,
or the longest tail of it that names a track in the library, so playlists
written on another machine with a different music root still match), then by
the "#EXTINF" artist - title line (the same artist|title key the iPod sync
uses). Entries that match nothing are reported back, not dropped silently.
"""

import logging
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .auth import require_user
from .db import fetch_all, write_tx
from .guards import json_only
from .names import song_key
from .playlists import MAX_ITEMS

log = logging.getLogger("musicweb.playlistimport")
router = APIRouter()

MAX_TEXT = 4 * 1024 * 1024
EXTINF = re.compile(r"^#EXTINF:\s*-?\d+(?:\.\d+)?\s*(?:[^,]*),(.*)$")


class ImportRequest(BaseModel):
    """Body of POST /api/playlists/import: the M3U text, and a name (else the file's #PLAYLIST, else a default)."""
    name: str = Field(default="", max_length=200)
    text: str = Field(min_length=1, max_length=MAX_TEXT)


def parse_m3u(text: str) -> tuple[str, list[dict]]:
    """(name from #PLAYLIST or "", entries [{path, artist, title}]) of an M3U text."""
    name = ""
    entries: list[dict] = []
    info: tuple[str, str] | None = None
    for raw in text.splitlines():
        line = raw.strip().lstrip("\ufeff")
        if not line:
            continue
        if line.startswith("#PLAYLIST:"):
            name = line[len("#PLAYLIST:"):].strip()
        elif line.startswith("#EXTINF"):
            m = EXTINF.match(line)
            label = m.group(1).strip() if m else ""
            artist, _, title = label.partition(" - ")
            info = (artist.strip(), title.strip()) if title else ("", label)
        elif line.startswith("#"):
            continue
        else:
            entries.append({"path": line, "artist": info[0] if info else "", "title": info[1] if info else ""})
            info = None
    return name, entries


def _tails(path: str) -> list[str]:
    """Candidate library paths for a file path, longest tail first: a/b/c.mp3, b/c.mp3, c.mp3."""
    parts = [p for p in re.split(r"[\\/]+", path.strip()) if p and p != "."]
    if parts and re.match(r"^[A-Za-z]:$", parts[0]):
        parts = parts[1:]
    return ["/".join(parts[i:]) for i in range(len(parts))]


def match_entries(entries: list[dict]) -> tuple[list[str], list[dict]]:
    """(library paths in playlist order, entries that matched nothing)."""
    wanted = {t for e in entries for t in _tails(e["path"])}
    by_path = {r["path"]: r["path"] for r in fetch_all("SELECT path FROM tracks WHERE path = ANY(%(p)s)", {"p": list(wanted)})}
    keys = {song_key(e["artist"], e["title"]) for e in entries if e["title"]}
    by_key: dict[str, str] = {}
    if keys:
        for r in fetch_all("SELECT artist, primary_artist, title, path FROM tracks"):
            for k in (song_key(r["artist"], r["title"]), song_key(r["primary_artist"], r["title"])):
                if k in keys:
                    by_key.setdefault(k, r["path"])
    paths: list[str] = []
    unknown: list[dict] = []
    for e in entries:
        hit = next((by_path[t] for t in _tails(e["path"]) if t in by_path), None)
        if hit is None and e["title"]:
            hit = by_key.get(song_key(e["artist"], e["title"]))
        if hit is None:
            unknown.append(e)
        elif hit not in paths:
            paths.append(hit)
    return paths, unknown


@router.post("/api/playlists/import")
def import_m3u(body: ImportRequest, request: Request, user: dict = Depends(require_user)):
    """Make a new playlist (mine) from an M3U text."""
    json_only(request)
    found, entries = parse_m3u(body.text)
    name = body.name.strip() or found or "Imported playlist"
    if not entries:
        raise HTTPException(400, "No songs in the file.")
    if len(entries) > MAX_ITEMS:
        raise HTTPException(400, f"A playlist holds at most {MAX_ITEMS} songs.")
    paths, unknown = match_entries(entries)
    rows = {r["path"]: r for r in fetch_all(
        "SELECT path, norm_artist, norm_title FROM tracks WHERE path = ANY(%(p)s)", {"p": paths})}
    with write_tx() as conn:
        pl = conn.execute("INSERT INTO playlists (name, user_id) VALUES (%(n)s, %(uid)s) RETURNING id, name",
                          {"n": name, "uid": user["id"]}).fetchone()
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO playlist_items (playlist_id, position, ref, norm_artist, norm_title)
                   VALUES (%(id)s, %(pos)s, %(ref)s, %(a)s, %(t)s)""",
                [{"id": pl["id"], "pos": n, "ref": p, "a": rows[p]["norm_artist"], "t": rows[p]["norm_title"]}
                 for n, p in enumerate(paths) if p in rows])
    log.info("playlist import %r for user %s: %d matched, %d unknown", name, user["id"], len(paths), len(unknown))
    return {"id": pl["id"], "name": pl["name"], "added": len(paths),
            "unknown": [{"path": e["path"], "label": f"{e['artist']} - {e['title']}".strip(" -")} for e in unknown[:50]],
            "unknown_total": len(unknown)}
