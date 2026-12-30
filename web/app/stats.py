"""Library-wide statistics for the dashboard, computed in one request."""
from fastapi import APIRouter, Query

from . import libcache
from .db import fetch_all, fetch_one
from .sqlparts import GENRE_COUNTS, HIRES, LOSSLESS, YEAR, by_name
from .version import VERSION

router = APIRouter()

# Bitrate bands: lossy encodes first, then lossless ranges.
BITRATE_BANDS = """
    CASE WHEN bitrate_kbps < 128 THEN 0 WHEN bitrate_kbps < 192 THEN 1
         WHEN bitrate_kbps < 256 THEN 2 WHEN bitrate_kbps < 320 THEN 3
         WHEN bitrate_kbps < 500 THEN 4 WHEN bitrate_kbps < 1000 THEN 5
         WHEN bitrate_kbps < 1500 THEN 6 ELSE 7 END
"""
BAND_LABELS = ["< 128", "128-191", "192-255", "256-319", "320-499",
               "500-999", "1000-1499", "1500+"]


@router.get("/api/summary")
def summary():
    """Small header figures shown on every page (kept until the library changes),
    and the release that runs."""
    return {**libcache.remember("summary", keep=True, compute=lambda: fetch_one(
        """SELECT count(*) AS tracks, count(DISTINCT folder_artist) AS artists,
                  sum(size_bytes) AS bytes, sum(length_s) AS seconds,
                  max(loaded_at) AS loaded_at
           FROM tracks"""
    )), "version": VERSION}


# The n folders whose newest file is newest, found among the `window` newest files
# (read from the index tracks_newest) and only then summed up: grouping all the
# songs took 180 ms on 55,000. A folder outside the window cannot be newer than
# one inside, so the answer is the same once the window holds n folders.
RECENT_SQL = """
    WITH newest AS (SELECT folder_artist, album_dir, mtime FROM tracks
                    ORDER BY mtime DESC NULLS LAST LIMIT %(window)s),
         f AS (SELECT folder_artist, album_dir FROM newest GROUP BY 1, 2
               ORDER BY max(mtime) DESC LIMIT %(n)s)
    SELECT t.folder_artist AS artist, t.album_dir AS dir,
           mode() WITHIN GROUP (ORDER BY NULLIF(t.album, '')) AS album,
           count(*) AS tracks, max(t.mtime) AS added, min(t.path) AS first_path
    FROM tracks t JOIN f ON t.folder_artist = f.folder_artist AND t.album_dir = f.album_dir
    GROUP BY 1, 2 ORDER BY max(t.mtime) DESC
"""


def _recent(n: int) -> list[dict]:
    """The n most recently changed folders: a window of newest files first, made
    larger (and at last the whole library, window NULL) while it holds fewer folders."""
    for window in (2000, 20000, None):
        rows = fetch_all(RECENT_SQL, {"n": n, "window": window})
        if len(rows) >= n or window is None:
            return rows
    return rows


@router.get("/api/recent")
def recent(n: int = 18):
    """Most recently changed album folders (and Mix folders) by file mtime (kept until the library changes)."""
    n = max(1, min(n, 60))
    return libcache.remember(("recent", n), lambda: _recent(n))


# One row per real album folder (Mix and loose singles left out), for Cover Flow.
# {where} narrows to one genre (IN_GENRE) or nothing ("").
ALBUMS_SQL = """
    SELECT folder_artist AS artist, album_dir AS dir,
           mode() WITHIN GROUP (ORDER BY NULLIF(album, '')) AS album,
           count(*) AS tracks, max(mtime) AS added
    FROM tracks WHERE album_dir NOT IN ('Mix', '') {where}
    GROUP BY 1, 2 ORDER BY {order} LIMIT %(n)s
"""
# Albums with at least one song of the genre (all their songs counted); the
# inner part is served by the GIN index on tracks.genres.
IN_GENRE = """AND (folder_artist, album_dir) IN (
    SELECT folder_artist, album_dir FROM tracks WHERE genres @> ARRAY[md_genre_key(%(genre)s)])"""
# Leaves out the compilations: the sorter files them under "Various Artists"
# (older libraries may use VA or Various).
NO_VA = "AND lower(folder_artist) NOT IN ('various artists', 'various', 'va', 'v.a.')"
# An album's title: its tracks' most common album tag.
ALBUM_TITLE = "mode() WITHIN GROUP (ORDER BY NULLIF(album, ''))"
# How `sort` orders the albums; anything else falls back to "artist".
ALBUM_ORDERS = {
    "artist": f"{by_name('folder_artist')}, {by_name('album_dir')}",
    "recent": "max(mtime) DESC",
    "title": f"{by_name(ALBUM_TITLE)}, {by_name('folder_artist')}",
}


@router.get("/api/albums")
def albums(sort: str = "artist", n: int = 2000, genre: str = Query("", max_length=200),
           no_va: bool = False):
    """Every album folder for the Cover Flow wall: artist, folder, title and
    track count, ordered by `sort` (artist, recent or title); with `genre`,
    only the albums that have songs of that genre; with `no_va`, without the
    Various Artists compilations."""
    order = ALBUM_ORDERS.get(sort, ALBUM_ORDERS["artist"])
    n = max(1, min(n, 5000))
    genre = genre.strip()
    where = (IN_GENRE if genre else "") + (" " + NO_VA if no_va else "")
    sql = ALBUMS_SQL.format(order=order, where=where)
    # The plain walls (no genre, the app's own size) are kept: Cover Flow opens on them.
    return libcache.remember(("albums", order, n, genre.lower(), no_va),
                             lambda: {"albums": fetch_all(sql, {"n": n, "genre": genre})},
                             keep=not genre and not no_va and n == 2000)


@router.get("/api/stats")
def stats():
    """Everything the dashboard shows, in one answer: totals, formats, bitrate bands,
    sample rates, top artists by tracks and by size, decades, top genres and the most
    recently changed folders. Kept until the library changes."""
    return libcache.remember("stats", _stats, keep=True)


def _stats() -> dict:
    """The dashboard's figures, worked out now (see stats())."""
    totals = fetch_one(
        f"""SELECT count(*) AS tracks,
                   count(DISTINCT folder_artist) AS artists,
                   count(DISTINCT (folder_artist, album_dir)) FILTER (WHERE album_dir NOT IN ('Mix', '')) AS albums,
                   count(*) FILTER (WHERE album_dir = 'Mix') AS singles,
                   sum(size_bytes) AS bytes, sum(length_s) AS seconds,
                   count(*) FILTER (WHERE {LOSSLESS}) AS lossless_tracks,
                   sum(size_bytes) FILTER (WHERE {LOSSLESS}) AS lossless_bytes,
                   count(*) FILTER (WHERE {HIRES}) AS hires_tracks,
                   max(loaded_at) AS loaded_at
            FROM tracks t"""
    )
    formats = fetch_all(
        "SELECT ext AS format, count(*) AS tracks, sum(size_bytes) AS bytes,"
        " sum(length_s) AS seconds FROM tracks GROUP BY 1 ORDER BY 2 DESC"
    )
    bitrate_rows = fetch_all(
        f"SELECT {BITRATE_BANDS} AS band, count(*) AS tracks FROM tracks GROUP BY 1"
    )
    counts = {r["band"]: r["tracks"] for r in bitrate_rows}
    bitrates = [{"label": label, "tracks": counts.get(i, 0)} for i, label in enumerate(BAND_LABELS)]

    sample_rates = fetch_all(
        f"""SELECT sample_rate, CASE WHEN {LOSSLESS} THEN bits_per_sample ELSE 0 END AS bits,
                   count(*) AS tracks
            FROM tracks t WHERE sample_rate > 0 GROUP BY 1, 2 ORDER BY 3 DESC"""
    )
    top_tracks = fetch_all(
        "SELECT folder_artist AS name, tracks, albums, gb FROM artists ORDER BY tracks DESC LIMIT 15"
    )
    top_size = fetch_all(
        "SELECT folder_artist AS name, tracks, albums, gb FROM artists ORDER BY gb DESC LIMIT 15"
    )
    years = fetch_all(
        f"""SELECT ({YEAR} / 10) * 10 AS decade, count(*) AS tracks FROM tracks t
            WHERE {YEAR} BETWEEN 1900 AND 2100 GROUP BY 1 ORDER BY 1"""
    )
    # Each genre once per file, multi-value tags split (same rule as the genre filter).
    genres = fetch_all(GENRE_COUNTS.format(where="TRUE") + " LIMIT 12")
    recent_rows = _recent(12)
    return {
        "totals": totals, "formats": formats, "bitrates": bitrates,
        "sample_rates": sample_rates, "top_by_tracks": top_tracks,
        "top_by_size": top_size, "decades": years, "genres": genres, "recent": recent_rows,
    }
