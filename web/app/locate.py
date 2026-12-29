"""Find songs again after their files moved.

A browser keeps the play queue across page loads, and a page that has been
open for a while still shows the paths it was given. Meanwhile the Sort page
may have moved those files. The player sends what it has and gets the current
library row back for each song, or null when the song is gone:

  POST /api/tracks/locate   {items: [{path, artist?, title?}]}
                            -> {tracks: {<path sent>: TRACK row | null}}

A song is looked for, in this order:
  1. at the path that was sent (nothing moved);
  2. where Music Dash moved that file to (path_moves, see relink.py);
  3. by artist + title: the best copy of the same song (duplicates ranking);
  4. by file name, when exactly one library file has that name (untagged files).
"""
from collections import defaultdict

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from .db import fetch_all
from .dupes import QUALITY
from .relink import follow
from .names import norm
from .sqlparts import TRACK_COLUMNS
from .guards import json_only

router = APIRouter()

MAX_ITEMS = 5000   # more than a browser keeps in its queue (queuememory.js)


class Item(BaseModel):
    """One song as the browser knows it; artist and title help when the path is gone."""
    path: str = Field(min_length=1, max_length=4096)
    artist: str = Field(default="", max_length=1000)
    title: str = Field(default="", max_length=1000)


class LocateRequest(BaseModel):
    """Body of POST /api/tracks/locate."""
    items: list[Item] = Field(max_length=MAX_ITEMS)


def _by_path(paths: list[str]) -> dict[str, dict]:
    """Library rows (TRACK_COLUMNS) for the paths that exist, keyed by path."""
    if not paths:
        return {}
    rows = fetch_all(f"SELECT {TRACK_COLUMNS} FROM tracks t WHERE t.path = ANY(%(p)s)", {"p": paths})
    return {r["path"]: r for r in rows}


def _by_song(items: list[Item]) -> dict[str, dict]:
    """Sent path -> the best library copy with the same title by the same artist.

    The library stores the normalised title and the normalised *first* credited
    artist ("A feat. B" -> "a"), so a row matches when its artist key starts
    the artist that was sent, or the other way round.
    """
    titles = {norm(it.title) for it in items} - {""}
    if not titles:
        return {}
    rows = fetch_all(
        f"""SELECT t.norm_artist, t.norm_title, {TRACK_COLUMNS} FROM tracks t
            WHERE t.norm_title = ANY(%(t)s) ORDER BY {QUALITY}""", {"t": list(titles)})
    by_title = defaultdict(list)
    for r in rows:
        by_title[r.pop("norm_title")].append(r)
    found = {}
    for it in items:
        artist = norm(it.artist)
        for r in by_title.get(norm(it.title), []):   # best copy first
            key = r["norm_artist"] or ""
            if key and artist and (artist.startswith(key) or key.startswith(artist)):
                found[it.path] = {k: v for k, v in r.items() if k != "norm_artist"}
                break
    return found


def _by_filename(paths: list[str]) -> dict[str, dict]:
    """Sent path -> the library row with the same file name, when that name is unique."""
    names = {p.rsplit("/", 1)[-1]: p for p in paths}
    if not names:
        return {}
    rows = fetch_all(f"SELECT {TRACK_COLUMNS} FROM tracks t WHERE t.filename = ANY(%(n)s)", {"n": list(names)})
    by_name = defaultdict(list)
    for r in rows:
        by_name[r["filename"]].append(r)
    return {names[name]: copies[0] for name, copies in by_name.items() if len(copies) == 1}


@router.post("/api/tracks/locate")
def locate(body: LocateRequest, request: Request):
    """The current library row for each song sent, or null when it is gone (see the module docstring)."""
    json_only(request)
    items = list({it.path: it for it in body.items}.values())
    found: dict[str, dict | None] = dict(_by_path([it.path for it in items]))
    missing = [it for it in items if it.path not in found]
    if missing:
        moved = follow([it.path for it in missing])
        rows = _by_path(list(set(moved.values())))
        found.update({old: rows[new] for old, new in moved.items() if new in rows})
        missing = [it for it in missing if it.path not in found]
    if missing:
        found.update(_by_song(missing))
        missing = [it for it in missing if it.path not in found]
    if missing:
        found.update(_by_filename([it.path for it in missing]))
    return {"tracks": {it.path: found.get(it.path) for it in items}}
