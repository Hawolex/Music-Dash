"""Album lists for music apps (getAlbumList2 / getAlbumList, starred albums).

Grouping 55,000 tracks into albums took 0.2-0.8 s per request, and apps ask for
these lists on every home screen. The grouped albums are the same for every
user, so they are worked out once and kept in memory until the library changes
(libcache), together with each album's place in every fixed order (computed by
Postgres, so names sort exactly as elsewhere: by_name). A request then needs
only the user's own stars, plays or ratings, read from their small tables.
"""
import random

from .. import libcache
from ..db import fetch_all
from ..sqlparts import YEAR, by_name
from .catalog import ALBUM_WHERE_BASE
from .numbers import to_int

# Every album with what an <album> node needs, plus its rank in each fixed order.
# Equal values are ordered by artist folder and album folder, so pages never overlap.
SUMMARY_SQL = f"""
WITH a AS (
  SELECT t.folder_artist AS artist, t.album_dir AS dir,
         mode() WITHIN GROUP (ORDER BY NULLIF(t.album, '')) AS album,
         max({YEAR}) AS year,
         count(*) AS songs, sum(t.length_s) AS seconds, max(t.mtime) AS created,
         mode() WITHIN GROUP (ORDER BY t.genres[1]) AS genre_key,
         (array_agg(DISTINCT t.genres[1]) FILTER (WHERE cardinality(t.genres) > 0))[1:5] AS genre_keys,
         max(t.date) AS max_date,
         max(NULLIF(substring(t.date from '^\\d{{4}}'), '')::int) AS date_year
  FROM tracks t WHERE {ALBUM_WHERE_BASE}
  GROUP BY t.folder_artist, t.album_dir)
SELECT a.*,
       row_number() OVER (ORDER BY created DESC, {by_name('artist')}, {by_name('dir')}) AS by_newest,
       row_number() OVER (ORDER BY {by_name('album')}, {by_name('artist')}, {by_name('dir')}) AS by_title,
       row_number() OVER (ORDER BY {by_name('artist')}, max_date, {by_name('dir')}) AS by_artist,
       row_number() OVER (ORDER BY max_date, {by_name('artist')}, {by_name('dir')}) AS by_date
FROM a"""

# The fields of a summary row that go into an <album> node (album_tree).
NODE_FIELDS = ("artist", "dir", "album", "year", "songs", "seconds", "created", "genre_key", "genre_keys")

# Which fixed order each list type uses; the other types are built per user below.
FIXED_ORDER = {"newest": "by_newest", "alphabeticalbyname": "by_title", "alphabeticalbyartist": "by_artist"}


def _summary() -> list[dict]:
    """Every album, in "newest first" order (from memory until the library changes).
    Each row also carries `find`: its title, folder and artist folder in lower case, for search."""
    def load():
        """Read the summary from Postgres and add the search text."""
        rows = sorted(fetch_all(SUMMARY_SQL), key=lambda r: r["by_newest"])
        for r in rows:
            r["find"] = "\x01".join((r["album"] or "", r["dir"], r["artist"])).lower()
        return rows
    return libcache.remember(("subsonic-albums",), load)


def _key(row: dict) -> str:
    """An album's favorite reference: "artist folder/album folder"."""
    return f"{row['artist']}/{row['dir']}"


def _stars(uid: int) -> dict:
    """This user's album stars: favorite reference -> time starred."""
    rows = fetch_all("SELECT ref, created_at FROM favorites WHERE user_id = %(uid)s AND kind = 'album'", {"uid": uid})
    return {r["ref"]: r["created_at"] for r in rows}


def _node_row(row: dict, stars: dict) -> dict:
    """A summary row as the row album_tree expects, with this user's star time."""
    return {**{k: row[k] for k in NODE_FIELDS}, "starred_at": stars.get(_key(row))}


def _per_album(sql: str, uid: int) -> dict:
    """Per-album figures from a query grouped by (artist, dir), keyed by favorite reference."""
    return {f"{r['artist']}/{r['dir']}": r for r in fetch_all(sql, {"uid": uid})}


def _int(params, key: str, default: int) -> int:
    """A query parameter as an int, or the default when missing or not a number."""
    return to_int(params.get(key, default), default)


def album_rows(uid: int, params) -> list[dict]:
    """The album rows for a getAlbumList(2) request (type, size, offset, fromYear/toYear,
    genre), ready for album_tree. Unknown types mean "newest"."""
    atype = (params.get("type") or "newest").lower()
    size = max(1, min(_int(params, "size", 10), 500))
    offset = max(0, _int(params, "offset", 0))
    albums = _summary()  # newest first
    stars = _stars(uid)

    if atype in FIXED_ORDER:
        rank = FIXED_ORDER[atype]
        albums = albums if rank == "by_newest" else sorted(albums, key=lambda r: r[rank])
    elif atype == "random":
        albums = random.sample(albums, min(len(albums), offset + size))
    elif atype == "byyear":
        lo, hi = _int(params, "fromYear", 0), _int(params, "toYear", 9999)
        low, high = min(lo, hi), max(lo, hi)
        albums = sorted((r for r in albums if r["date_year"] is not None and low <= r["date_year"] <= high),
                        key=lambda r: r["by_date"], reverse=lo > hi)
    elif atype == "bygenre":
        keys = {f"{r['artist']}/{r['dir']}" for r in fetch_all(
            f"""SELECT DISTINCT t.folder_artist AS artist, t.album_dir AS dir FROM tracks t
                WHERE {ALBUM_WHERE_BASE} AND t.genres @> ARRAY[md_genre_key(%(genre)s)]""",
            {"genre": (params.get("genre") or "").strip()})}
        albums = [r for r in albums if _key(r) in keys]
    elif atype == "starred":
        albums = [r for r in albums if _key(r) in stars]
    elif atype in ("recent", "frequent"):
        # This user's plays per album: how many, and the last one. Counted per song
        # first, so only each played song (not each play) is looked up in tracks:
        # 440 -> 180 ms for 100,000 plays.
        played = _per_album(
            f"""WITH per_song AS (SELECT path, count(*) AS plays, max(played_at) AS last
                                  FROM plays WHERE user_id = %(uid)s GROUP BY path)
                SELECT t.folder_artist AS artist, t.album_dir AS dir, sum(p.plays)::int AS plays, max(p.last) AS last
                FROM per_song p JOIN tracks t ON t.path = p.path
                WHERE {ALBUM_WHERE_BASE} GROUP BY 1, 2""", uid)
        albums = [r for r in albums if _key(r) in played]
        albums.sort(key=lambda r: played[_key(r)]["last"], reverse=True)
        if atype == "frequent":
            albums.sort(key=lambda r: played[_key(r)]["plays"], reverse=True)
    elif atype == "highest":
        # This user's ratings per album: the average, then how many songs are rated.
        rated = _per_album(
            f"""SELECT t.folder_artist AS artist, t.album_dir AS dir, avg(r.rating) AS average, count(r.rating) AS rated
                FROM ratings r JOIN tracks t ON t.path = r.path
                WHERE r.user_id = %(uid)s AND r.rating IS NOT NULL AND {ALBUM_WHERE_BASE} GROUP BY 1, 2""", uid)
        albums = [r for r in albums if _key(r) in rated]
        albums.sort(key=lambda r: (rated[_key(r)]["average"], rated[_key(r)]["rated"]), reverse=True)

    return [_node_row(r, stars) for r in albums[offset:offset + size]]


def starred_album_rows(uid: int) -> list[dict]:
    """This user's starred albums, newest star first, ready for album_tree."""
    stars = _stars(uid)
    rows = [_node_row(r, stars) for r in _summary() if _key(r) in stars]
    return sorted(rows, key=lambda r: r["starred_at"], reverse=True)


def search_rows(uid: int, text: str, count: int, offset: int) -> list[dict]:
    """Albums whose title, folder or artist folder hold every word of `text` (case
    ignored, any order: "linkin park hybrid theory"; all for ""), newest first,
    ready for album_tree."""
    words = text.lower().split()
    found = [r for r in _summary() if all(w in r["find"] for w in words)] if words else _summary()
    stars = _stars(uid)
    return [_node_row(r, stars) for r in found[offset:offset + count]]
