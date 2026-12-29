"""Track search: free text plus structured filters, sortable and paginated.

Free text is split into words (the first eight count); every word must match
artist, title, album, the artist folder or the file name (case-insensitive
ILIKE). With ~27k rows a sequential scan answers in a few milliseconds, so no
extra index on `tracks` is needed for that; only the genre filter uses one (GIN
on tracks.genres). Results carry the asking user's star and rating, which can
also be filtered and sorted on. /api/facets gives the filter controls their
value lists.
"""
from fastapi import APIRouter, Depends, Query

from .auth import require_user
from .db import fetch_all
from .sqlparts import GENRE_COUNTS, HIRES, LOSSLESS, TRACK_COLUMNS, YEAR

router = APIRouter()

# Whitelisted sort keys -> SQL expressions (never interpolate user input).
SORTS = {
    "artist": "lower(COALESCE(NULLIF(t.artist, ''), t.folder_artist))",
    "title": "lower(COALESCE(NULLIF(t.title, ''), t.filename))",
    "album": "lower(t.album)",
    "year": YEAR,
    "length": "t.length_s",
    "bitrate": "t.bitrate_kbps",
    "quality": "t.sample_rate * 100 + t.bits_per_sample",
    "size": "t.size_bytes",
    "added": "t.mtime",
    "format": "t.ext",
    "genre": "lower(t.genre)",
}
# Per-user columns: the star (favourite) and the rating of the asking user.
STARRED = "EXISTS (SELECT 1 FROM favorites f WHERE f.user_id = %(uid)s AND f.kind = 'track' AND f.ref = t.path)"
RATING = "(SELECT r.rating FROM ratings r WHERE r.user_id = %(uid)s AND r.path = t.path)"
USER_SORTS = {"starred": f"({STARRED})::int", "rating": f"COALESCE({RATING}, 0)"}


def _escape_like(term: str) -> str:
    """Escape \\, % and _ so user text matches literally inside an ILIKE pattern."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_filters(*, q, ext, lossless, hires, min_bitrate, sample_rate, artist, album,
                  genre, year_from, year_to, len_min, len_max, kind):
    """Return (where_sql, params) for the given filter values."""
    where, params = [], {}

    for i, word in enumerate((q or "").split()[:8]):
        key = f"w{i}"
        params[key] = f"%{_escape_like(word)}%"
        where.append(
            f"(t.artist ILIKE %({key})s OR t.title ILIKE %({key})s OR t.album ILIKE %({key})s"
            f" OR t.folder_artist ILIKE %({key})s OR t.filename ILIKE %({key})s)"
        )

    exts = [e for e in (ext or "").lower().split(",") if e in ("mp3", "flac", "m4a")]
    if exts:
        params["exts"] = exts
        where.append("t.ext = ANY(%(exts)s)")
    if lossless:
        where.append(LOSSLESS)
    if hires:
        where.append(HIRES)
    if min_bitrate:
        params["minbr"] = min_bitrate
        where.append("t.bitrate_kbps >= %(minbr)s")
    if sample_rate:
        params["sr"] = sample_rate
        where.append("t.sample_rate = %(sr)s")
    if artist:
        params["artist"] = artist
        where.append("t.folder_artist = %(artist)s")
    if album:
        params["album"] = f"%{_escape_like(album)}%"
        where.append("t.album ILIKE %(album)s")
    if genre.strip():
        # Matches a file when any of its genres equals this one (case-insensitive);
        # served by the GIN index on tracks.genres.
        params["genre"] = genre.strip()
        where.append("t.genres @> ARRAY[md_genre_key(%(genre)s)]")
    if year_from:
        params["yf"] = year_from
        where.append(f"{YEAR} >= %(yf)s")
    if year_to:
        params["yt"] = year_to
        where.append(f"{YEAR} <= %(yt)s")
    if len_min is not None:
        params["lmin"] = len_min
        where.append("t.length_s >= %(lmin)s")
    if len_max is not None:
        params["lmax"] = len_max
        where.append("t.length_s <= %(lmax)s")
    if kind == "mix":
        where.append("t.album_dir = 'Mix'")
    elif kind == "album":
        where.append("t.album_dir <> 'Mix'")

    return (" AND ".join(where) or "TRUE"), params


@router.get("/api/search")
def search(
    q: str = "",
    ext: str = "",
    lossless: bool = False,
    hires: bool = False,
    min_bitrate: int | None = Query(None, ge=0, le=10000),
    sample_rate: int | None = Query(None, ge=0, le=400000),
    artist: str = "",
    album: str = "",
    genre: str = "",
    year_from: int | None = Query(None, ge=0, le=3000),
    year_to: int | None = Query(None, ge=0, le=3000),
    len_min: float | None = Query(None, ge=0),
    len_max: float | None = Query(None, ge=0),
    kind: str = Query("all", pattern="^(all|album|mix)$"),
    starred: bool = False,
    min_rating: int | None = Query(None, ge=1, le=5),
    sort: str = "relevance",
    dir: str = Query("asc", pattern="^(asc|desc)$"),
    page: int = Query(1, ge=1, le=10000),
    size: int = Query(50, ge=1, le=200),
    user: dict = Depends(require_user),
):
    """One page of tracks matching the free text and filters, each with the asking
    user's star and rating.

    `starred` and `min_rating` narrow to the user's own stars and ratings. `sort`
    is a key of SORTS or USER_SORTS, or "random" (a fresh draw on every request,
    so only its first page is meaningful: it is what "Play a mix" of a genre
    asks for). Anything else means relevance when there is free text (exact
    title, then title/artist prefix, then artist-folder prefix), and newest
    files first when there is none.
    """
    where, params = build_filters(
        q=q, ext=ext, lossless=lossless, hires=hires, min_bitrate=min_bitrate,
        sample_rate=sample_rate, artist=artist, album=album, genre=genre, year_from=year_from,
        year_to=year_to, len_min=len_min, len_max=len_max, kind=kind,
    )
    # Mine only: starred songs, songs rated at least min_rating.
    params["uid"] = user["id"]
    if starred:
        where += f" AND {STARRED}"
    if min_rating:
        params["minr"] = min_rating
        where += f" AND COALESCE({RATING}, 0) >= %(minr)s"

    direction = "DESC" if dir == "desc" else "ASC"
    tiebreak = "lower(t.folder_artist), lower(t.album_dir), t.path"
    if sort in USER_SORTS:
        order = f"{USER_SORTS[sort]} {direction}, {tiebreak}"
    elif sort in SORTS:
        order = f"{SORTS[sort]} {direction} NULLS LAST, {tiebreak}"
    elif sort == "random":
        order = "random()"
    elif q.strip():
        # Relevance: exact title, then title/artist prefix, then everything else.
        params["exact"] = q.strip()
        params["prefix"] = _escape_like(q.strip()) + "%"
        order = (
            "(lower(t.title) = lower(%(exact)s)) DESC,"
            " (t.title ILIKE %(prefix)s OR t.artist ILIKE %(prefix)s) DESC,"
            " (t.folder_artist ILIKE %(prefix)s) DESC, " + tiebreak
        )
    else:
        order = "t.mtime DESC, " + tiebreak

    params["limit"] = size
    params["offset"] = (page - 1) * size
    rows = fetch_all(
        f"""SELECT {TRACK_COLUMNS}, {STARRED} AS starred, {RATING} AS rating, count(*) OVER () AS total
            FROM tracks t WHERE {where}
            ORDER BY {order} LIMIT %(limit)s OFFSET %(offset)s""",
        params,
    )
    total = rows[0]["total"] if rows else 0
    for r in rows:
        r.pop("total", None)
    return {"total": total, "page": page, "size": size, "items": rows}


@router.get("/api/facets")
def facets():
    """Value lists for the filter controls."""
    return {
        "sample_rates": fetch_all(
            "SELECT sample_rate AS value, count(*) AS n FROM tracks"
            " WHERE sample_rate > 0 GROUP BY 1 ORDER BY 1"
        ),
        "years": fetch_all(
            f"SELECT min({YEAR}) AS min, max({YEAR}) AS max FROM tracks t"
            f" WHERE {YEAR} BETWEEN 1900 AND 2100"
        )[0],
        "formats": fetch_all("SELECT ext AS value, count(*) AS n FROM tracks GROUP BY 1 ORDER BY 2 DESC"),
        "genres": fetch_all(GENRE_COUNTS.format(where="TRUE") + " LIMIT 500"),
    }
