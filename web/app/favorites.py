"""Favourites ("stars") for albums, artists and tracks, plus an M3U export for syncing.

A starred track is stored by path together with its normalised artist + title,
so when the organiser moves or renames the file the star follows the song (the
best copy by the duplicates ranking is used). A starred album is stored as
"folder_artist/album_dir", a starred artist as its folder_artist. Stars are
per user: every query here carries the logged-in user's id (%(uid)s).
"""
import urllib.parse

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from .auth import require_user
from .db import execute_write, fetch_all, fetch_one
from .dupes import QUALITY
from .guards import json_only
from .sqlparts import TRACK_COLUMNS, YEAR, by_name

router = APIRouter()

# Each starred track resolved to a current file: the same path if it still
# exists, else the best copy with the same normalised artist + title.
RESOLVED_TRACKS = f"""
    SELECT f.created_at, f.ref, r.path
    FROM favorites f
    CROSS JOIN LATERAL (
        SELECT t.path FROM tracks t
        WHERE t.path = f.ref
           OR (t.norm_artist = f.norm_artist AND t.norm_title = f.norm_title AND f.norm_title <> '')
        ORDER BY (t.path = f.ref) DESC, {QUALITY}
        LIMIT 1) r
    WHERE f.kind = 'track' AND f.user_id = %(uid)s"""

# My starred refs of one kind, as a sub-select.
MINE = "SELECT ref FROM favorites WHERE user_id = %(uid)s AND kind = "

# A starred album's tracks: its ref "artist folder/album folder" split in two, so
# the lookup uses the (folder_artist, album_dir) index instead of reading every
# track. Neither folder name can hold a "/", so the first one splits the ref.
ALBUM_TRACKS = ("strpos(f.ref, '/') > 0 AND t.folder_artist = split_part(f.ref, '/', 1) "
                "AND t.album_dir = substr(f.ref, strpos(f.ref, '/') + 1)")

# The paths of every starred track (current file), and every track of a starred album or artist.
ALL_STARRED_PATHS = f"""
    SELECT path FROM ({RESOLVED_TRACKS}) x
    UNION SELECT t.path FROM favorites f JOIN tracks t ON {ALBUM_TRACKS}
          WHERE f.user_id = %(uid)s AND f.kind = 'album'
    UNION SELECT t.path FROM favorites f JOIN tracks t ON t.folder_artist = f.ref
          WHERE f.user_id = %(uid)s AND f.kind = 'artist'"""


class Star(BaseModel):
    """Body of POST /api/favorites: what to star (a track path, "folder_artist/album_dir" or an artist folder), and on or off."""
    kind: str = Field(pattern="^(track|album|artist)$")
    ref: str = Field(min_length=1, max_length=4096)
    on: bool = True


@router.get("/api/favorites/keys")
def keys(user: dict = Depends(require_user)):
    """My starred refs, so the UI can draw filled stars: track paths (stored and resolved), album refs and artist refs."""
    p = {"uid": user["id"]}
    tracks = fetch_all(f"SELECT path, ref FROM ({RESOLVED_TRACKS}) x", p)
    albums = fetch_all(f"{MINE}'album'", p)
    artists = fetch_all(f"{MINE}'artist'", p)
    return {
        "tracks": sorted({r["path"] for r in tracks} | {r["ref"] for r in tracks}),
        "albums": [r["ref"] for r in albums],
        "artists": [r["ref"] for r in artists],
    }


def set_star(uid: int, kind: str, ref: str, on: bool) -> None:
    """Star (on) or unstar (off) one track path, "folder_artist/album_dir" album or
    artist folder for a user. Raises 404 when starring something not in the library.
    Shared by /api/favorites and the Subsonic /rest/star and /rest/unstar endpoints.
    """
    s = Star(kind=kind, ref=ref, on=on)
    if s.kind == "track":
        row = fetch_one("SELECT norm_artist, norm_title FROM tracks WHERE path = %(p)s", {"p": s.ref})
        if s.on and not row:
            raise HTTPException(404, "Track not found")
        if s.on:
            execute_write(
                """INSERT INTO favorites (user_id, kind, ref, norm_artist, norm_title)
                   VALUES (%(uid)s, 'track', %(r)s, %(a)s, %(t)s)
                   ON CONFLICT (user_id, kind, ref) DO NOTHING""",
                {"uid": uid, "r": s.ref, "a": row["norm_artist"], "t": row["norm_title"]})
        else:
            # Also drop a star stored under an older path of the same song.
            execute_write(
                """DELETE FROM favorites WHERE user_id = %(uid)s AND kind = 'track' AND (ref = %(r)s
                   OR (%(t)s <> '' AND norm_artist = %(a)s AND norm_title = %(t)s))""",
                {"uid": uid, "r": s.ref, "a": row["norm_artist"] if row else None,
                 "t": row["norm_title"] if row else ""})
    elif s.kind == "artist":
        if s.on:
            if not fetch_one("SELECT 1 FROM tracks WHERE folder_artist = %(a)s LIMIT 1", {"a": s.ref}):
                raise HTTPException(404, "Artist not found")
            execute_write("""INSERT INTO favorites (user_id, kind, ref) VALUES (%(uid)s, 'artist', %(r)s)
                             ON CONFLICT DO NOTHING""", {"uid": uid, "r": s.ref})
        else:
            execute_write("DELETE FROM favorites WHERE user_id = %(uid)s AND kind = 'artist' AND ref = %(r)s",
                          {"uid": uid, "r": s.ref})
    else:
        artist, _, album_dir = s.ref.partition("/")
        if s.on:
            if not fetch_one("SELECT 1 FROM tracks WHERE folder_artist = %(a)s AND album_dir = %(d)s LIMIT 1",
                             {"a": artist, "d": album_dir}):
                raise HTTPException(404, "Album not found")
            execute_write("""INSERT INTO favorites (user_id, kind, ref) VALUES (%(uid)s, 'album', %(r)s)
                             ON CONFLICT DO NOTHING""", {"uid": uid, "r": s.ref})
        else:
            execute_write("DELETE FROM favorites WHERE user_id = %(uid)s AND kind = 'album' AND ref = %(r)s",
                          {"uid": uid, "r": s.ref})


@router.post("/api/favorites")
def star(s: Star, request: Request, user: dict = Depends(require_user)):
    """Star or unstar one album, artist or track (for me)."""
    json_only(request)
    set_star(user["id"], s.kind, s.ref, s.on)
    return {"kind": s.kind, "ref": s.ref, "on": s.on}


def _album_rows(uid: int):
    """The user's starred albums, newest star first, with album title, year, track count, size and length.

    A starred album whose folder is no longer in the library still gets a row
    (0 tracks; artist and dir NULL).
    """
    return fetch_all(
        f"""SELECT f.ref, f.created_at, t.folder_artist AS artist, t.album_dir AS dir,
                  mode() WITHIN GROUP (ORDER BY NULLIF(t.album, '')) AS album,
                  max({YEAR}) AS year,
                  count(t.path) AS tracks, sum(t.size_bytes) AS bytes, sum(t.length_s) AS seconds
           FROM favorites f
           LEFT JOIN tracks t ON {ALBUM_TRACKS}
           WHERE f.kind = 'album' AND f.user_id = %(uid)s
           GROUP BY f.ref, f.created_at, t.folder_artist, t.album_dir
           ORDER BY f.created_at DESC""", {"uid": uid})


@router.get("/api/favorites")
def favorites(user: dict = Depends(require_user)):
    """My starred artists and albums (with size) and starred tracks (current files), newest first, plus the total they add up to."""
    p = {"uid": user["id"]}
    albums = _album_rows(user["id"])
    artists = fetch_all(
        """SELECT f.ref AS name, count(t.path) AS tracks,
                  coalesce(round(sum(t.size_bytes) / 1e9, 1), 0) AS gb
           FROM favorites f LEFT JOIN tracks t ON t.folder_artist = f.ref
           WHERE f.kind = 'artist' AND f.user_id = %(uid)s
           GROUP BY f.ref, f.created_at ORDER BY f.created_at DESC""", p)
    tracks = fetch_all(
        f"""SELECT {TRACK_COLUMNS} FROM ({RESOLVED_TRACKS}) r
            JOIN tracks t ON t.path = r.path ORDER BY r.created_at DESC""", p)
    total = fetch_one(
        f"""SELECT count(*) AS tracks, coalesce(sum(size_bytes), 0) AS bytes FROM tracks
            WHERE path IN ({ALL_STARRED_PATHS})""", p)
    return {"artists": artists, "albums": albums, "tracks": tracks, "total": total}


@router.get("/api/favorites.m3u", response_class=PlainTextResponse)
def m3u(prefix: str = Query("", max_length=1024), user: dict = Depends(require_user)):
    """Extended M3U of every starred track and every track of a starred album or artist.

    Paths are relative to the library; pass ?prefix=/mnt/music (or a Windows
    path) to make them absolute for the machine that syncs the iPod.
    """
    rows = fetch_all(
        f"""SELECT {TRACK_COLUMNS} FROM tracks t
            WHERE t.path IN ({ALL_STARRED_PATHS})
            ORDER BY {by_name('t.folder_artist')}, {by_name('t.album_dir')}, t.path""", {"uid": user["id"]})
    sep = "\\" if "\\" in prefix else "/"
    base = prefix.rstrip("/\\")
    lines = ["#EXTM3U"]
    for t in rows:
        lines.append(f"#EXTINF:{int(t['length_s'] or 0)},{t['artist']} - {t['title']}")
        rel = t["path"].replace("/", sep) if sep == "\\" else t["path"]
        lines.append(f"{base}{sep}{rel}" if base else rel)
    name = urllib.parse.quote("Music Dash favorites.m3u8")
    return PlainTextResponse("\n".join(lines) + "\n", media_type="audio/x-mpegurl; charset=utf-8",
                             headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}"})
