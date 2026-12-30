"""Bring a playlist from the iPod into this Music Dash.

A playlist made by iTunes or by another Music Dash server is on the iPod but
not here. The browser sends its name and, in play order, the song_key
(artist|title) of each of its songs; this module creates a Music Dash
playlist with the library track for each song this library has. Songs the
library lacks are reported back (the iPod page can add them with
"Add to this MD" first).
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import playlists
from .auth import require_user
from .db import fetch_all, write_tx
from .names import song_key
from .sqlparts import LOSSLESS
from .guards import json_only

router = APIRouter()


class FromIpod(BaseModel):
    """Body of POST /api/playlists/from-ipod: the iPod playlist's name and the
    song_key (artist|title) of each of its songs, in play order."""
    name: str = Field(min_length=1, max_length=200)
    keys: list[str] = Field(max_length=playlists.MAX_ITEMS)
    ipod: bool = True  # keep it on the iPod with the next sync from here
    dry: bool = False  # only report which songs are missing; create nothing


def paths_for_keys(keys: list[str]) -> dict[str, str]:
    """song_key -> the best library path for it (lossless first, then the largest file)."""
    wanted = set(keys)
    if not wanted:
        return {}
    rows = fetch_all(f"""SELECT t.path, t.artist, t.primary_artist, t.title, t.filename
                         FROM tracks t ORDER BY {LOSSLESS} DESC, t.size_bytes DESC""")
    out: dict[str, str] = {}
    for r in rows:
        title = r["title"] or r["filename"].rsplit(".", 1)[0]
        for k in (song_key(r["artist"], title), song_key(r["primary_artist"], title)):
            if k in wanted and k not in out:
                out[k] = r["path"]
    return out


class Keys(BaseModel):
    """Body of POST /api/ipod/resolve: the song keys (artist|title) to look up in the library."""
    keys: list[str] = Field(max_length=playlists.MAX_ITEMS)


@router.post("/api/ipod/resolve")
def resolve(body: Keys, request: Request):
    """Library paths for song keys (artist|title) from an iPod song list, for
    putting back songs another program removed: {tracks: [{key, path}]}."""
    json_only(request)
    found = paths_for_keys(body.keys)
    return {"tracks": [{"key": k, "path": found[k]} for k in dict.fromkeys(body.keys) if k in found]}


@router.post("/api/playlists/from-ipod")
def from_ipod(body: FromIpod, request: Request, user: dict = Depends(require_user)):
    """Create a playlist (mine) from an iPod playlist's songs, or refill my list
    with that name; returns {id, name, added, missing, reused}. With `dry`
    nothing is created and the answer is {found, missing}."""
    json_only(request)
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "Give the playlist a name.")
    found = paths_for_keys(body.keys)
    paths = list(dict.fromkeys(found[k] for k in body.keys if k in found))
    missing = [k for k in dict.fromkeys(body.keys) if k not in found]
    if body.dry:
        return {"found": len(paths), "missing": missing}
    if not paths:
        raise HTTPException(400, "None of the playlist's songs are in this library yet.")
    # A list with the same name here (say, synced by the other Music Dash
    # server) is refilled with the iPod's songs, not doubled. A smart list of
    # that name is left alone (its rules choose its songs): a new list is made.
    with write_tx() as conn:
        row = conn.execute("""SELECT id FROM playlists WHERE lower(name) = lower(%(n)s) AND user_id = %(uid)s
                              AND rules IS NULL ORDER BY id LIMIT 1""", {"n": name, "uid": user["id"]}).fetchone()
        reused = row is not None
        if reused:
            conn.execute("DELETE FROM playlist_items WHERE playlist_id = %(id)s", {"id": row["id"]})
            conn.execute("UPDATE playlists SET ipod = ipod OR %(i)s, updated_at = now() WHERE id = %(id)s",
                         {"id": row["id"], "i": body.ipod})
        else:
            row = conn.execute("INSERT INTO playlists (name, ipod, user_id) VALUES (%(n)s, %(i)s, %(uid)s) RETURNING id",
                               {"n": name, "i": body.ipod, "uid": user["id"]}).fetchone()
    pid = row["id"]
    added = 0
    for i in range(0, len(paths), 5000):  # AddTracks takes 5000 paths at a time
        added += playlists.add_tracks(pid, playlists.AddTracks(paths=paths[i:i + 5000]), request, user)["added"]
    return {"id": pid, "name": name, "added": added, "missing": missing, "reused": reused}
