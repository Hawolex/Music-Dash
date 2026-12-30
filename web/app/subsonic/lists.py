"""Lists: album lists, starred items, random and by-genre songs, now playing.

getAlbumList2 / getAlbumList are the home screen's rows (Recently added, By
name, Random, By year, By genre, Starred). getStarred2 / getStarred are the
Favorites screen. getRandomSongs and getSongsByGenre feed shuffle and genre
play. Everything reuses the shared album and song shapes.
"""
import random

from .. import artistindex
from ..db import fetch_all
from ..sqlparts import by_name
from .albumlist import _int, album_rows, starred_album_rows
from .catalog import album_tree, artist_tree
from .annotate import playing_now
from .models import SONG_COLUMNS, song_tree
from .resume import entries


def _directory_album(node: dict) -> dict:
    """An id3 <album> node reshaped as a legacy directory <album> (title + isDir + parent)."""
    return {**node, "title": node["name"], "isDir": True, "parent": node["artistId"]}


def get_album_list2(params, user) -> dict:
    """Album lists in the id3 shape (getAlbumList2)."""
    albums = [album_tree(r) for r in album_rows(user["id"], params)]
    return {"albumList2": {"album": albums}}


def get_album_list(params, user) -> dict:
    """Album lists in the legacy directory shape (getAlbumList)."""
    albums = [_directory_album(album_tree(r)) for r in album_rows(user["id"], params)]
    return {"albumList": {"album": albums}}


def _starred_artists(uid: int) -> list[dict]:
    """This user's starred artists as <artist> nodes, newest star first."""
    stars = artistindex.stars(uid)
    rows = [{"name": a["name"], "albums": a["albums"], "starred_at": stars[a["name"]]}
            for a in artistindex.all_artists() if a["name"] in stars]
    return [artist_tree(r) for r in sorted(rows, key=lambda r: r["starred_at"], reverse=True)]


# A track this user has starred (its star subquery is not null).
STARRED_TRACK = ("EXISTS (SELECT 1 FROM favorites f "
                 "WHERE f.user_id = %(uid)s AND f.kind = 'track' AND f.ref = t.path)")


def _starred_songs(uid: int) -> list[dict]:
    """This user's starred songs as <song> nodes, newest star first."""
    rows = fetch_all(
        f"""SELECT {SONG_COLUMNS} FROM tracks t
            WHERE {STARRED_TRACK} ORDER BY starred_at DESC NULLS LAST""", {"uid": uid})
    return [song_tree(r) for r in rows]


def get_starred2(params, user) -> dict:
    """Starred artists, albums and songs (id3 shape)."""
    uid = user["id"]
    albums = [album_tree(r) for r in starred_album_rows(uid)]
    return {"starred2": {"artist": _starred_artists(uid), "album": albums, "song": _starred_songs(uid)}}


def get_starred(params, user) -> dict:
    """Starred artists, albums and songs (legacy shape)."""
    uid = user["id"]
    albums = [_directory_album(album_tree(r)) for r in starred_album_rows(uid)]
    return {"starred": {"artist": _starred_artists(uid), "album": albums, "song": _starred_songs(uid)}}


def get_random_songs(params, user) -> dict:
    """A random set of songs, optionally within a genre or a year range."""
    size = max(1, min(_int(params, "size", 10), 500))
    where, sql = ["TRUE"], {"uid": user["id"], "limit": size}
    if params.get("genre"):
        sql["genre"] = params["genre"].strip()
        where.append("t.genres @> ARRAY[md_genre_key(%(genre)s)]")
    if params.get("fromYear") or params.get("toYear"):
        sql["lo"], sql["hi"] = _int(params, "fromYear", 0), _int(params, "toYear", 9999)
        where.append("NULLIF(substring(t.date from '^\\d{4}'), '')::int BETWEEN %(lo)s AND %(hi)s")
    # Draw the paths first, then build the song columns for the drawn ones only.
    rows = fetch_all(
        f"""WITH pick AS (SELECT t.path FROM tracks t WHERE {' AND '.join(where)}
                          ORDER BY random() LIMIT %(limit)s)
            SELECT {SONG_COLUMNS} FROM pick JOIN tracks t ON t.path = pick.path""", sql)
    random.shuffle(rows)
    return {"randomSongs": {"song": [song_tree(r) for r in rows]}}


def get_songs_by_genre(params, user) -> dict:
    """Songs of one genre (getSongsByGenre: genre, count, offset)."""
    size = max(1, min(_int(params, "count", 10), 500))
    offset = max(0, _int(params, "offset", 0))
    sql = {"uid": user["id"], "genre": (params.get("genre") or "").strip(),
           "limit": size, "offset": offset}
    rows = fetch_all(
        f"""SELECT {SONG_COLUMNS} FROM tracks t WHERE t.genres @> ARRAY[md_genre_key(%(genre)s)]
            ORDER BY {by_name('t.folder_artist')}, {by_name('t.album_dir')}, t.mtime, t.path
            LIMIT %(limit)s OFFSET %(offset)s""", sql)
    return {"songsByGenre": {"song": [song_tree(r) for r in rows]}}


def get_now_playing(params, user) -> dict:
    """What the caller's apps said they are playing (scrobble with submission=false) in the
    last minutes; an admin sees every user's, as users do not see each other otherwise."""
    current = [c for c in playing_now() if user["is_admin"] or c[1] == user["name"]]
    found = entries(user["id"], [tok for tok, *_ in current])
    return {"nowPlaying": {"entry": [
        {**found[tok], "username": name, "playerName": player or None, "minutesAgo": minutes, "playerId": 0}
        for tok, name, player, minutes in current if tok in found]}}
