"""Search: artists, albums and songs matching a query (search3 and search2).

A query matches an artist folder name, an album title or artist, or a song's
title, artist or album (case-insensitive substring). An empty query means "all"
(some clients fetch the whole library that way), bounded by the counts. search3
returns the id3 shapes, search2 the legacy directory shapes.
"""
from ..db import fetch_all
from ..search import _escape_like
from .catalog import ALBUM_SELECT, ALBUM_WHERE_BASE, ARTIST_STARRED_AT, album_tree, artist_tree
from .lists import _directory_album, _int
from .models import SONG_COLUMNS, song_tree


def _like(params) -> str:
    """The query as an ILIKE pattern ("%" for an empty query = match everything)."""
    q = (params.get("query") or "").strip()
    return "%" if not q else f"%{_escape_like(q)}%"


def _artists(uid: int, like: str, count: int, offset: int) -> list[dict]:
    """Artists whose folder name matches, as <artist> nodes."""
    rows = fetch_all(
        f"""SELECT a.folder_artist AS name, a.albums, {ARTIST_STARRED_AT} AS starred_at
            FROM artists a WHERE a.folder_artist ILIKE %(q)s
            ORDER BY lower(a.folder_artist) LIMIT %(lim)s OFFSET %(off)s""",
        {"uid": uid, "q": like, "lim": count, "off": offset})
    return [artist_tree(r) for r in rows]


def _albums(uid: int, like: str, count: int, offset: int) -> list[dict]:
    """Albums whose title or artist matches, as <album> nodes."""
    rows = fetch_all(
        f"""{ALBUM_SELECT} WHERE {ALBUM_WHERE_BASE} AND (t.album ILIKE %(q)s OR t.folder_artist ILIKE %(q)s)
            GROUP BY t.folder_artist, t.album_dir
            ORDER BY max(t.mtime) DESC LIMIT %(lim)s OFFSET %(off)s""",
        {"uid": uid, "q": like, "lim": count, "off": offset})
    return [album_tree(r) for r in rows]


def _songs(uid: int, like: str, count: int, offset: int) -> list[dict]:
    """Songs whose title, artist, album or file name matches, as <song> nodes."""
    rows = fetch_all(
        f"""SELECT {SONG_COLUMNS} FROM tracks t
            WHERE t.title ILIKE %(q)s OR t.artist ILIKE %(q)s OR t.album ILIKE %(q)s
               OR t.folder_artist ILIKE %(q)s OR t.filename ILIKE %(q)s
            ORDER BY lower(t.folder_artist), t.album_dir, t.mtime LIMIT %(lim)s OFFSET %(off)s""",
        {"uid": uid, "q": like, "lim": count, "off": offset})
    return [song_tree(r) for r in rows]


def _results(uid: int, params) -> tuple[list[dict], list[dict], list[dict]]:
    """(artists, albums, songs) for the request's query and count/offset parameters."""
    like = _like(params)
    artists = _artists(uid, like, _int(params, "artistCount", 20), _int(params, "artistOffset", 0))
    albums = _albums(uid, like, _int(params, "albumCount", 20), _int(params, "albumOffset", 0))
    songs = _songs(uid, like, _int(params, "songCount", 20), _int(params, "songOffset", 0))
    return artists, albums, songs


def search3(params, user) -> dict:
    """Search, id3 shapes."""
    artists, albums, songs = _results(user["id"], params)
    return {"searchResult3": {"artist": artists, "album": albums, "song": songs}}


def search2(params, user) -> dict:
    """Search, legacy directory shapes."""
    artists, albums, songs = _results(user["id"], params)
    return {"searchResult2": {"artist": artists, "album": [_directory_album(a) for a in albums], "song": songs}}
