"""Lists: album lists, starred items, random and by-genre songs, now playing.

getAlbumList2 / getAlbumList are the home screen's rows (Recently added, By
name, Random, By year, By genre, Starred). getStarred2 / getStarred are the
Favorites screen. getRandomSongs and getSongsByGenre feed shuffle and genre
play. Everything reuses the shared album and song shapes.
"""
from ..db import fetch_all
from .catalog import ALBUM_SELECT, ALBUM_WHERE_BASE, ARTIST_STARRED_AT, album_tree, artist_tree
from .annotate import playing_now
from .models import SONG_COLUMNS, song_tree
from .resume import entries

# This user's plays and ratings of one track (t.path), for the per-album aggregates below.
_PLAYS = "(SELECT count(*) FROM plays p WHERE p.user_id = %(uid)s AND p.path = t.path)"
_LAST_PLAYED = "(SELECT max(p.played_at) FROM plays p WHERE p.user_id = %(uid)s AND p.path = t.path)"
_RATING = "(SELECT r.rating FROM ratings r WHERE r.user_id = %(uid)s AND r.path = t.path)"

# getAlbumList types -> an ORDER BY over the grouped album row. "frequent",
# "recent" and "highest" are this user's most played, last played and best
# rated albums; only albums with a play (or a rating) are listed for them.
ALBUM_ORDER = {
    "newest": "max(t.mtime) DESC",
    "recent": f"max({_LAST_PLAYED}) DESC",
    "frequent": f"sum({_PLAYS}) DESC, max({_LAST_PLAYED}) DESC",
    "highest": f"avg({_RATING}) DESC, count({_RATING}) DESC",
    "alphabeticalbyname": "lower(mode() WITHIN GROUP (ORDER BY NULLIF(t.album, '')))",
    "alphabeticalbyartist": "lower(t.folder_artist), max(t.date)",
    "random": "random()",
}


def _int(params, key: str, default: int) -> int:
    """A query parameter as an int, or the default when missing or not a number."""
    try:
        return int(params.get(key, default))
    except (TypeError, ValueError):
        return default


def _album_rows(uid: int, params) -> list[dict]:
    """The grouped album rows for a getAlbumList(2) request (type, size, offset, year/genre)."""
    atype = (params.get("type") or "newest").lower()
    size = max(1, min(_int(params, "size", 10), 500))
    offset = max(0, _int(params, "offset", 0))
    where = [ALBUM_WHERE_BASE]
    having = []
    sql = {"uid": uid, "limit": size, "offset": offset}
    order = ALBUM_ORDER.get(atype, ALBUM_ORDER["newest"])

    if atype == "byyear":
        lo, hi = _int(params, "fromYear", 0), _int(params, "toYear", 9999)
        sql["lo"], sql["hi"] = min(lo, hi), max(lo, hi)
        having.append("max(NULLIF(substring(t.date from '^\\d{4}'), '')::int) BETWEEN %(lo)s AND %(hi)s")
        order = "max(t.date)" if lo <= hi else "max(t.date) DESC"
    elif atype == "bygenre":
        sql["genre"] = (params.get("genre") or "").strip()
        having.append("bool_or(t.genres @> ARRAY[md_genre_key(%(genre)s)])")
    elif atype in ("recent", "frequent"):
        having.append(f"max({_LAST_PLAYED}) IS NOT NULL")
    elif atype == "highest":
        having.append(f"count({_RATING}) > 0")
    elif atype == "starred":
        having.append("(SELECT fa.created_at FROM favorites fa WHERE fa.user_id = %(uid)s "
                      "AND fa.kind = 'album' AND fa.ref = t.folder_artist || '/' || t.album_dir) IS NOT NULL")

    having_sql = (" HAVING " + " AND ".join(having)) if having else ""
    return fetch_all(
        f"""{ALBUM_SELECT} WHERE {' AND '.join(where)}
            GROUP BY t.folder_artist, t.album_dir{having_sql}
            ORDER BY {order} LIMIT %(limit)s OFFSET %(offset)s""", sql)


def _directory_album(node: dict) -> dict:
    """An id3 <album> node reshaped as a legacy directory <album> (title + isDir + parent)."""
    return {**node, "title": node["name"], "isDir": True, "parent": node["artistId"]}


def get_album_list2(params, user) -> dict:
    """Album lists in the id3 shape (getAlbumList2)."""
    albums = [album_tree(r) for r in _album_rows(user["id"], params)]
    return {"albumList2": {"album": albums}}


def get_album_list(params, user) -> dict:
    """Album lists in the legacy directory shape (getAlbumList)."""
    albums = [_directory_album(album_tree(r)) for r in _album_rows(user["id"], params)]
    return {"albumList": {"album": albums}}


def _starred_albums(uid: int) -> list[dict]:
    """This user's starred albums as <album> nodes, newest star first."""
    rows = fetch_all(
        f"""{ALBUM_SELECT} WHERE {ALBUM_WHERE_BASE}
            GROUP BY t.folder_artist, t.album_dir
            HAVING (SELECT fa.created_at FROM favorites fa WHERE fa.user_id = %(uid)s
                    AND fa.kind = 'album' AND fa.ref = t.folder_artist || '/' || t.album_dir) IS NOT NULL
            ORDER BY starred_at DESC""", {"uid": uid})
    return [album_tree(r) for r in rows]


def _starred_artists(uid: int) -> list[dict]:
    """This user's starred artists as <artist> nodes."""
    rows = fetch_all(
        f"""SELECT a.folder_artist AS name, a.albums, {ARTIST_STARRED_AT} AS starred_at
            FROM artists a WHERE {ARTIST_STARRED_AT} IS NOT NULL ORDER BY starred_at DESC""", {"uid": uid})
    return [artist_tree(r) for r in rows]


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
    return {"starred2": {"artist": _starred_artists(uid), "album": _starred_albums(uid), "song": _starred_songs(uid)}}


def get_starred(params, user) -> dict:
    """Starred artists, albums and songs (legacy shape)."""
    uid = user["id"]
    albums = [_directory_album(a) for a in _starred_albums(uid)]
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
    rows = fetch_all(
        f"""SELECT {SONG_COLUMNS} FROM tracks t WHERE {' AND '.join(where)}
            ORDER BY random() LIMIT %(limit)s""", sql)
    return {"randomSongs": {"song": [song_tree(r) for r in rows]}}


def get_songs_by_genre(params, user) -> dict:
    """Songs of one genre (getSongsByGenre: genre, count, offset)."""
    size = max(1, min(_int(params, "count", 10), 500))
    offset = max(0, _int(params, "offset", 0))
    sql = {"uid": user["id"], "genre": (params.get("genre") or "").strip(),
           "limit": size, "offset": offset}
    rows = fetch_all(
        f"""SELECT {SONG_COLUMNS} FROM tracks t WHERE t.genres @> ARRAY[md_genre_key(%(genre)s)]
            ORDER BY t.folder_artist, t.album_dir, t.mtime LIMIT %(limit)s OFFSET %(offset)s""", sql)
    return {"songsByGenre": {"song": [song_tree(r) for r in rows]}}


def get_now_playing(params, user) -> dict:
    """What each user's app said it is playing (scrobble with submission=false) in the last minutes."""
    current = playing_now()
    found = entries(user["id"], [tok for tok, *_ in current])
    return {"nowPlaying": {"entry": [
        {**found[tok], "username": name, "playerName": player or None, "minutesAgo": minutes, "playerId": 0}
        for tok, name, player, minutes in current if tok in found]}}
