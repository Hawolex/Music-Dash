"""Track search: free text plus structured filters, sortable and paginated.

Free text is split into words (the first eight count); every word must match
artist, title, album, the artist folder or the file name (case-insensitive
substring, answered from a trigram index: SEARCH_TEXT in sqlparts.py). The genre
filter uses the GIN index on tracks.genres, "newest first" the index
tracks_newest, relevance the prefix indexes and tracks_by_folder (_relevance_hits). Results carry the asking user's star and rating, which can
also be filtered and sorted on. /api/facets gives the filter controls their
value lists.
"""
from fastapi import APIRouter, Depends, Query

from .auth import require_user
from . import artistindex, libcache
from .db import PLAN_EACH_TIME, fetch_all, fetch_one
from .sqlparts import GENRE_COUNTS, HIRES, LOSSLESS, SEARCH_TEXT, TRACK_COLUMNS, YEAR, by_name

router = APIRouter()

# Whitelisted sort keys -> SQL expressions (never interpolate user input).
SORTS = {
    "year": YEAR,
    "length": "t.length_s",
    "bitrate": "t.bitrate_kbps",
    "quality": "t.sample_rate * 100 + t.bits_per_sample",
    "size": "t.size_bytes",
    "added": "t.mtime",
    "format": "t.ext",
}
# Sort keys that are names: letters first, then digits and signs (by_name).
NAME_SORTS = {
    "artist": "COALESCE(NULLIF(t.artist, ''), t.folder_artist)",
    "title": "COALESCE(NULLIF(t.title, ''), t.filename)",
    "album": "t.album",
    "genre": "t.genre",
}
# Last sort keys, so equal values keep one order between pages. The index
# tracks_newest (db/sql/schema.sql) holds "newest first" followed by exactly these.
TIEBREAK = f"{by_name('t.folder_artist')}, {by_name('t.album_dir')}, t.path"
# Per-user columns: the star (favourite) and the rating of the asking user, from the
# two tables joined once (MINE) rather than looked up row by row.
MINE = """LEFT JOIN favorites f ON f.user_id = %(uid)s AND f.kind = 'track' AND f.ref = t.path
          LEFT JOIN ratings r ON r.user_id = %(uid)s AND r.path = t.path"""
STARRED = "(f.ref IS NOT NULL)"
RATING = "r.rating"
USER_SORTS = {"starred": f"{STARRED}::int", "rating": f"COALESCE({RATING}, 0)"}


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
        # One expression with a trigram index (md_search_text in db/sql/schema.sql)
        # instead of five ILIKEs that read every track.
        where.append(f"{SEARCH_TEXT} LIKE lower(%({key})s)")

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
        # The album is part of the indexed search text, so that LIKE narrows the
        # tracks through the trigram index first; the ILIKE then checks the album
        # itself. Without it every track was read (165 ms for 50 characters).
        where.append(f"{SEARCH_TEXT} LIKE lower(%(album)s) AND t.album ILIKE %(album)s")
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


def _count(where: str, params: dict, mine: bool) -> int:
    """How many tracks match `where`. Kept until the library changes, unless the
    filter is the user's own stars or ratings (those change without a rescan)."""
    sql = f"SELECT count(*) AS n FROM tracks t {MINE if mine else ''} WHERE {where}"
    plan = PLAN_EACH_TIME if "LIKE" in where else None   # search patterns: see db.PLAN_EACH_TIME
    if mine:
        return fetch_one(sql, params, prepare=plan)["n"]
    used = {k: v for k, v in params.items() if f"%({k})s" in where}
    key = ("search-count", where, tuple(sorted((k, str(v)) for k, v in used.items())))
    return libcache.remember(key, lambda: fetch_one(sql, used, prepare=plan)["n"])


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
    asks for). Anything else means relevance when there is free text (an
    artist named at the start or end of two or more words, then exact title,
    title/artist prefix, artist-folder prefix: see _relevance_hits), and newest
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
    tiebreak = TIEBREAK
    if sort in USER_SORTS:
        order = f"{USER_SORTS[sort]} {direction}, {tiebreak}"
    elif sort in SORTS:
        order = f"{SORTS[sort]} {direction} NULLS LAST, {tiebreak}"
    elif sort in NAME_SORTS:
        order = f"{by_name(NAME_SORTS[sort], direction + ' NULLS LAST')}, {tiebreak}"
    elif sort == "random":
        order = "random()"
    elif q.strip():
        # Relevance (artist named, exact title, title/artist prefix, artist-folder
        # prefix, the rest): one query per tier in _relevance_hits.
        params["exact"] = q.strip()
        params["prefix"] = _escape_like(q.strip()) + "%"
        order = None
    else:
        order = "t.mtime DESC NULLS LAST, " + tiebreak

    params["limit"] = size
    params["offset"] = (page - 1) * size
    # Three small queries instead of one big one: the page's paths in order (an
    # index can give "newest first" without sorting every track), the number of
    # matches, then the full rows (title from the file name, year, quality: regex
    # work) for this page alone rather than for every match.
    if order is None:
        hits = _relevance_hits(where, params)
    else:
        hits = fetch_all(
            f"""SELECT t.path, {STARRED} AS starred, {RATING} AS rating
                FROM tracks t {MINE} WHERE {where}
                ORDER BY {order} LIMIT %(limit)s OFFSET %(offset)s""",
            params, prepare=PLAN_EACH_TIME if "LIKE" in where else None,
        )
    total = _count(where, params, mine=starred or bool(min_rating))
    if not hits:
        # Nothing at all for a typed text: offer artists spelt nearly like it.
        suggest = artistindex.close_to(q) if q.strip() and not total and page == 1 else []
        return {"total": total, "page": page, "size": size, "items": [], "suggest": suggest}
    rows = {r["path"]: r for r in fetch_all(
        f"SELECT {TRACK_COLUMNS} FROM tracks t WHERE t.path = ANY(%(paths)s)", {"paths": [h["path"] for h in hits]})}
    items = [{**rows[h["path"]], "starred": h["starred"], "rating": h["rating"]} for h in hits if h["path"] in rows]
    return {"total": total, "page": page, "size": size, "items": items}


# Title, artist or artist folder starts with the search text: served by the three
# prefix indexes (tracks_title_prefix, tracks_artist_prefix, tracks_folder_prefix).
PREFIX_MATCH = ("(lower(t.title) LIKE lower(%(prefix)s) OR lower(t.artist) LIKE lower(%(prefix)s)"
                " OR lower(t.folder_artist) LIKE lower(%(prefix)s))")


def _named_split(q: str) -> tuple[list[str], list[str]]:
    """The ways a search of two or more words splits into an artist and a title,
    in lower case: "linkin park numb" -> heads ["linkin", "linkin park", "park numb",
    "numb"] with the rest of the words as tails ["park numb", "numb", "linkin",
    "linkin park"]. Both orders count: "numb linkin park" finds the same song."""
    words = q.lower().split()[:8]
    heads, tails = [], []
    for i in range(1, len(words)):
        front, back = " ".join(words[:i]), " ".join(words[i:])
        heads += [front, back]
        tails += [back, front]
    return heads, tails


# An artist (tag or folder) named in full at the start or end of the search: an
# equality the prefix indexes answer at once.
NAMED_MATCH = "(lower(t.folder_artist) = ANY(%(heads)s) OR lower(t.artist) = ANY(%(heads)s))"


def _relevance_hits(where: str, params: dict) -> list[dict]:
    """One page of matches in relevance order, tier after tier:

    1. with two words or more, songs by an artist the search names at its start or
       end ("linkin park numb"): the song whose title is the rest of the words first,
       then the album of that name ("linkin park hybrid theory"), then titles that
       start with it;
    2. songs whose title, artist or artist folder starts with the text (exact title
       first, then title or artist, then artist folder);
    3. all other matches by name (TIEBREAK).

    One query per tier instead of one ORDER BY over every match: tiers 1 and 2 come
    from the prefix indexes, tier 3 from walking tracks_by_folder in name order until
    the page is full. One ORDER BY had to work out the sort keys of every match:
    180-200 ms for one or two letters, which match nearly every song.
    """
    offset, want = params["offset"], params["offset"] + params["limit"]
    columns = f"t.path, {STARRED} AS starred, {RATING} AS rating"
    heads, tails = _named_split(params["exact"])
    params = {**params, "heads": heads, "tails": tails,
              "tail_prefixes": [_escape_like(t) + "%" for t in tails]}
    tiers = []
    if heads:
        tiers.append((NAMED_MATCH,
                      "COALESCE(lower(t.title) = ANY(%(tails)s), false) DESC, "
                      "COALESCE(lower(t.album) = ANY(%(tails)s), false) DESC, "
                      "COALESCE(lower(t.title) LIKE ANY(%(tail_prefixes)s), false) DESC, " + TIEBREAK))
    tiers.append((PREFIX_MATCH,
                  "COALESCE(lower(t.title) = lower(%(exact)s), false) DESC, "
                  "COALESCE(lower(t.title) LIKE lower(%(prefix)s) OR lower(t.artist) LIKE lower(%(prefix)s), false) DESC, "
                  "COALESCE(lower(t.folder_artist) LIKE lower(%(prefix)s), false) DESC, " + TIEBREAK))
    hits: list[dict] = []
    for i, (match, order) in enumerate(tiers):
        not_before = "".join(f" AND NOT COALESCE({m}, false)" for m, _ in tiers[:i])
        hits += fetch_all(
            f"""SELECT {columns} FROM tracks t {MINE} WHERE {where} AND {match}{not_before}
                ORDER BY {order} LIMIT %(want)s""",
            {**params, "want": want - len(hits)}, prepare=PLAN_EACH_TIME,
        )
        if len(hits) >= want:
            return hits[offset:want]
    # Every song of the earlier tiers is in `hits`: the rest of the page follows them.
    not_before = " AND ".join(f"NOT COALESCE({m}, false)" for m, _ in tiers)
    rest = fetch_all(
        f"""SELECT {columns} FROM tracks t {MINE} WHERE {where} AND {not_before}
            ORDER BY {TIEBREAK} LIMIT %(rest_limit)s OFFSET %(rest_offset)s""",
        {**params, "rest_limit": want - max(offset, len(hits)), "rest_offset": max(0, offset - len(hits))},
        prepare=PLAN_EACH_TIME,
    )
    return hits[offset:] + rest


@router.get("/api/facets")
def facets():
    """Value lists for the filter controls (kept until the library changes)."""
    return libcache.remember("facets", _facets, keep=True)


def _facets() -> dict:
    """The filter controls' value lists, worked out now."""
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
