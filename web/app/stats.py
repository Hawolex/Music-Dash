"""Library-wide statistics for the dashboard, computed in one request."""
from fastapi import APIRouter

from .db import fetch_all, fetch_one
from .sqlparts import GENRE_COUNTS, HIRES, LOSSLESS, YEAR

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
    """Small header figures shown on every page."""
    return fetch_one(
        """SELECT count(*) AS tracks, count(DISTINCT folder_artist) AS artists,
                  sum(size_bytes) AS bytes, sum(length_s) AS seconds,
                  max(loaded_at) AS loaded_at
           FROM tracks"""
    )


RECENT_SQL = """
    SELECT folder_artist AS artist, album_dir AS dir,
           mode() WITHIN GROUP (ORDER BY NULLIF(album, '')) AS album,
           count(*) AS tracks, max(mtime) AS added, min(path) AS first_path
    FROM tracks GROUP BY 1, 2 ORDER BY max(mtime) DESC LIMIT %(n)s
"""


@router.get("/api/recent")
def recent(n: int = 18):
    """Most recently changed album folders (and Mix folders) by file mtime."""
    return fetch_all(RECENT_SQL, {"n": max(1, min(n, 60))})


# One row per real album folder (Mix and loose singles left out), for Cover Flow.
ALBUMS_SQL = """
    SELECT folder_artist AS artist, album_dir AS dir,
           mode() WITHIN GROUP (ORDER BY NULLIF(album, '')) AS album,
           count(*) AS tracks, max(mtime) AS added
    FROM tracks WHERE album_dir NOT IN ('Mix', '')
    GROUP BY 1, 2 ORDER BY {order} LIMIT %(n)s
"""
# How `sort` orders the albums; anything else falls back to "artist".
ALBUM_ORDERS = {
    "artist": "lower(folder_artist), lower(album_dir)",
    "recent": "max(mtime) DESC",
    "title": "lower(mode() WITHIN GROUP (ORDER BY NULLIF(album, ''))), lower(folder_artist)",
}


@router.get("/api/albums")
def albums(sort: str = "artist", n: int = 2000):
    """Every album folder for the Cover Flow wall: artist, folder, title and
    track count, ordered by `sort` (artist, recent or title)."""
    order = ALBUM_ORDERS.get(sort, ALBUM_ORDERS["artist"])
    return {"albums": fetch_all(ALBUMS_SQL.format(order=order), {"n": max(1, min(n, 5000))})}


@router.get("/api/stats")
def stats():
    """Everything the dashboard shows, in one answer: totals, formats, bitrate bands,
    sample rates, top artists by tracks and by size, decades, top genres and the most
    recently changed folders."""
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
    recent_rows = fetch_all(RECENT_SQL, {"n": 12})
    return {
        "totals": totals, "formats": formats, "bitrates": bitrates,
        "sample_rates": sample_rates, "top_by_tracks": top_tracks,
        "top_by_size": top_size, "decades": years, "genres": genres, "recent": recent_rows,
    }
