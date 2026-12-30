"""Browse endpoints: artist index, a single artist, and a single album."""
from fastapi import APIRouter, HTTPException, Query

from . import artistindex
from .db import fetch_all, fetch_one
from .sqlparts import DISCNO, GENRE_COUNTS, LOSSLESS, TRACK_COLUMNS, TRACKNO, YEAR, by_name

router = APIRouter()

# How `sort` orders the artist index: a key over one artistindex row.
ARTIST_SORTS = {
    "name": lambda a: a["name_rank"],
    "tracks": lambda a: (-a["tracks"], a["name_rank"]),
    "albums": lambda a: (-a["albums"], a["name_rank"]),
    "gb": lambda a: (-a["gb"], a["name_rank"]),
}


@router.get("/api/artists")
def artists(
    q: str = "",
    sort: str = Query("tracks", pattern="^(name|tracks|albums|gb)$"),
    page: int = Query(1, ge=1, le=10000),
    size: int = Query(60, ge=1, le=200),
):
    """One page of the artist index (top-level library folders) with track, album and
    size figures. `q` filters by text in the name; with the default sort, names that
    start with it come first. Worked out in memory from artistindex."""
    text = q.strip().lower()
    rows = artistindex.matching(text) if text else artistindex.all_artists()
    order = ARTIST_SORTS[sort]
    if text and sort == "tracks":
        rows = sorted(rows, key=lambda a: (not a["name"].lower().startswith(text), order(a)))
    else:
        rows = sorted(rows, key=order)
    start = (page - 1) * size
    items = [{k: a[k] for k in ("name", "tracks", "albums", "gb")} for a in rows[start:start + size]]
    return {"total": len(rows), "page": page, "size": size, "items": items}


@router.get("/api/artist")
def artist(name: str):
    """The artist page for one artist folder: totals, its album folders (newest year
    first) and its loose singles (files in Mix or directly in the folder). 404 when
    the folder has no tracks."""
    stats = fetch_one(
        f"""SELECT count(*) AS tracks,
                   count(DISTINCT t.album_dir) FILTER (WHERE t.album_dir NOT IN ('Mix', '')) AS albums,
                   count(*) FILTER (WHERE t.album_dir = 'Mix') AS singles,
                   sum(t.size_bytes) AS bytes, sum(t.length_s) AS seconds,
                   count(*) FILTER (WHERE {LOSSLESS}) AS lossless,
                   min({YEAR}) FILTER (WHERE {YEAR} BETWEEN 1900 AND 2100) AS year_min,
                   max({YEAR}) FILTER (WHERE {YEAR} BETWEEN 1900 AND 2100) AS year_max,
                   max(t.mtime) AS last_added,
                   (SELECT array_agg(genre ORDER BY tracks DESC, genre) FROM (
                       {GENRE_COUNTS.format(where="t.folder_artist = %(n)s")} LIMIT 4) x) AS genres,
                   (SELECT json_object_agg(ext, n) FROM (
                       SELECT ext, count(*) AS n FROM tracks WHERE folder_artist = %(n)s
                       GROUP BY 1) y) AS formats
            FROM tracks t WHERE t.folder_artist = %(n)s""",
        {"n": name},
    )
    if not stats or not stats["tracks"]:
        raise HTTPException(404, "Artist not found")

    albums = fetch_all(
        f"""SELECT t.album_dir AS dir,
                   mode() WITHIN GROUP (ORDER BY NULLIF(t.album, '')) AS album,
                   max({YEAR}) AS year, count(*) AS tracks, max(t.mtime) AS added,
                   sum(t.length_s) AS seconds, sum(t.size_bytes) AS bytes,
                   array_agg(DISTINCT t.ext) AS formats,
                   bool_and({LOSSLESS}) AS lossless,
                   max(t.sample_rate) AS max_rate, max(t.bits_per_sample) AS max_bits,
                   round(avg(t.bitrate_kbps)) AS avg_bitrate
            FROM tracks t
            WHERE t.folder_artist = %(n)s AND t.album_dir NOT IN ('Mix', '')
            GROUP BY t.album_dir
            ORDER BY max({YEAR}) DESC NULLS LAST, {by_name('t.album_dir')}""",
        {"n": name},
    )
    singles = fetch_all(
        f"""SELECT {TRACK_COLUMNS} FROM tracks t
            WHERE t.folder_artist = %(n)s AND t.album_dir IN ('Mix', '')
            ORDER BY t.mtime DESC, {by_name('t.title')}""",
        {"n": name},
    )
    return {"name": name, "stats": stats, "albums": albums, "singles": singles}


@router.get("/api/artist/tracks")
def artist_tracks(name: str):
    """Every song in the artist's album folders (not their singles), grouped by
    folder and each folder in disc and track order: {"albums": {dir: [track, ...]}}.
    One query for "Play all", "Add to playlist" and "Add to iPod" on an artist page,
    instead of one /api/album call per album."""
    rows = fetch_all(
        f"""SELECT {TRACK_COLUMNS}, t.albumartist, t.origalbum, t.origalbumartist, t.album_dir AS _dir
            FROM tracks t WHERE t.folder_artist = %(a)s AND t.album_dir NOT IN ('Mix', '')
            ORDER BY t.album_dir, {DISCNO} NULLS FIRST, {TRACKNO} NULLS LAST, t.filename""",
        {"a": name},
    )
    albums: dict[str, list] = {}
    for row in rows:
        albums.setdefault(row.pop("_dir"), []).append(row)
    return {"albums": albums}


@router.get("/api/album")
def album(artist: str, dir: str):
    """The album page for one album folder: its tracks in disc and track order, and
    title, album artist, year and genre taken from the most common tag value.
    404 when the folder has no tracks."""
    tracks = fetch_all(
        f"""SELECT {TRACK_COLUMNS}, t.albumartist, t.origalbum, t.origalbumartist
            FROM tracks t WHERE t.folder_artist = %(a)s AND t.album_dir = %(d)s
            ORDER BY {DISCNO} NULLS FIRST, {TRACKNO} NULLS LAST, t.filename""",
        {"a": artist, "d": dir},
    )
    if not tracks:
        raise HTTPException(404, "Album not found")

    def most_common(key):
        """The value most tracks have in this column (empty ones ignored), or None."""
        values = [t[key] for t in tracks if t.get(key)]
        return max(set(values), key=values.count) if values else None

    return {
        "artist": artist,
        "dir": dir,
        "title": most_common("album") or dir,
        "albumartist": most_common("albumartist") or artist,
        "year": most_common("year"),
        "genre": most_common("genre"),
        "seconds": sum(t["length_s"] or 0 for t in tracks),
        "bytes": sum(t["size_bytes"] or 0 for t in tracks),
        "discs": len({t["disc"] for t in tracks if t["disc"]}) or 1,
        "tracks": tracks,
    }
