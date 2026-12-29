"""Artist and album info, an artist's top songs, and similar songs (radio).

Music Dash keeps no biographies or online artist data, so getArtistInfo(2)
and getAlbumInfo(2) answer with what the library itself knows: similar
artists are the ones sharing the most genres with this one (tracks.genres).
getTopSongs ranks an artist's songs by how often they were played in the apps
(plays), then by rating and stars. getSimilarSongs(2) is the "radio" or
"instant mix" of an artist, album or song (see _mix_seed and _similar_songs):
some songs by the same artist, the rest from other artists sharing the most
genres with it, a few per artist, shuffled; with no genre to go on, a random mix.
"""
import random

from ..db import fetch_all, fetch_one
from . import ids
from .catalog import ARTIST_STARRED_AT, artist_tree
from .models import SONG_COLUMNS, song_tree
from .respond import ApiError, ERR_MISSING_PARAM, ERR_NOT_FOUND

SAME_ARTIST_SHARE = 0.3   # part of a similar-songs mix taken from the seed's own artist
PER_ARTIST = 3            # songs of any one other artist in a similar-songs mix
# Folder names that hold compilations: "the same artist" is then the song's own artist.
COMPILATION_FOLDERS = ("various artists", "va")


def _int(params, key: str, default: int, top: int) -> int:
    """A count parameter, between 1 and `top` (default when missing or not a number)."""
    try:
        return max(1, min(int(params.get(key, default)), top))
    except (TypeError, ValueError):
        return default


def _seed(token: str) -> tuple[str, list[str], str | None]:
    """(artist folder, genre keys, song path or None) behind an artist, album or song id."""
    kind = ids.kind_of(token)
    if kind == ids.ARTIST:
        artist = ids.artist_name(token)
        if artist:
            row = fetch_one("""SELECT coalesce(array_agg(DISTINCT g), '{}') AS g
                               FROM tracks, unnest(genres) g WHERE folder_artist = %(a)s""", {"a": artist})
            return artist, row["g"] if row else [], None
    elif kind == ids.ALBUM:
        parts = ids.album_parts(token)
        if parts:
            row = fetch_one("""SELECT coalesce(array_agg(DISTINCT g), '{}') AS g FROM tracks, unnest(genres) g
                               WHERE folder_artist = %(a)s AND album_dir = %(d)s""", {"a": parts[0], "d": parts[1]})
            return parts[0], row["g"] if row else [], None
    elif kind == ids.SONG:
        path = ids.song_path(token)
        row = fetch_one("SELECT folder_artist, genres FROM tracks WHERE path = %(p)s", {"p": path}) if path else None
        if row:
            return row["folder_artist"], row["genres"] or [], path
    raise ApiError(ERR_NOT_FOUND, "No artist, album or song with that id.")


def _similar_artists(uid: int, artist: str, genres: list[str], count: int) -> list[dict]:
    """Artists sharing the most genres with this one (then the most songs in them), as artist nodes."""
    if not genres:
        return []
    rows = fetch_all(
        f"""SELECT a.folder_artist AS name, a.albums, {ARTIST_STARRED_AT} AS starred_at
            FROM (SELECT t.folder_artist, count(DISTINCT g) AS shared, count(*) AS songs
                  FROM tracks t, unnest(t.genres) g
                  WHERE t.genres && %(g)s::text[] AND g = ANY(%(g)s::text[]) AND t.folder_artist <> %(a)s
                  GROUP BY t.folder_artist ORDER BY shared DESC, songs DESC LIMIT %(n)s) s
            JOIN artists a ON a.folder_artist = s.folder_artist
            ORDER BY s.shared DESC, s.songs DESC""",
        {"uid": uid, "g": genres, "a": artist, "n": count})
    return [artist_tree(r) for r in rows]


def _artist_info(params, user) -> dict:
    """The body of getArtistInfo and getArtistInfo2: no biography, similar artists by genre."""
    token = params.get("id") or ""
    if not token:
        raise ApiError(ERR_MISSING_PARAM, "Required parameter 'id' is missing.")
    artist, genres, _ = _seed(token)
    count = _int(params, "count", 20, 100)
    return {"biography": None, "musicBrainzId": None, "lastFmUrl": None,
            "similarArtist": _similar_artists(user["id"], artist, genres, count)}


def get_artist_info(params, user) -> dict:
    """getArtistInfo (folder-based clients)."""
    return {"artistInfo": _artist_info(params, user)}


def get_artist_info2(params, user) -> dict:
    """getArtistInfo2 (ID3-based clients)."""
    return {"artistInfo2": _artist_info(params, user)}


def _album_info(params) -> dict:
    """The body of getAlbumInfo(2): the album exists, but there are no notes to give."""
    parts = ids.album_parts(params.get("id") or "")
    if not parts:
        raise ApiError(ERR_NOT_FOUND, "No album with that id.")
    return {"notes": None, "musicBrainzId": None, "lastFmUrl": None}


def get_album_info(params, user) -> dict:
    """getAlbumInfo."""
    return {"albumInfo": _album_info(params)}


def get_album_info2(params, user) -> dict:
    """getAlbumInfo2."""
    return {"albumInfo": _album_info(params)}


# --------------------------------------------------------------------------- songs

def get_top_songs(params, user) -> dict:
    """An artist's most played songs (all users' plays), then the best rated and starred
    (getTopSongs: `artist` is a name, `count` default 50)."""
    name = (params.get("artist") or "").strip()
    if not name:
        raise ApiError(ERR_MISSING_PARAM, "Required parameter 'artist' is missing.")
    count = _int(params, "count", 50, 500)
    rows = fetch_all(
        f"""SELECT {SONG_COLUMNS},
                   (SELECT count(*) FROM plays p WHERE p.path = t.path) AS plays,
                   (SELECT avg(r.rating) FROM ratings r WHERE r.path = t.path) AS avg_rating,
                   (SELECT count(*) FROM favorites f WHERE f.kind = 'track' AND f.ref = t.path) AS stars
            FROM tracks t
            WHERE lower(t.folder_artist) = lower(%(a)s) OR lower(t.primary_artist) = lower(%(a)s)
            ORDER BY plays DESC, avg_rating DESC NULLS LAST, stars DESC, t.album_dir, t.path
            LIMIT %(n)s""", {"uid": user["id"], "a": name, "n": count})
    return {"topSongs": {"song": [song_tree(r) for r in rows]}}


def _mix_seed(token: str) -> tuple[str | None, list[str], str | None]:
    """(artist, genre keys, song path or None) to build a mix around.

    For a song the artist is the one credited on it (primary_artist), so a song
    from a "Various Artists" compilation mixes with that artist and not with the
    whole compilation folder. A song without genres borrows its artist's genres in
    the library, then its album's. A compilation folder itself has no artist."""
    if ids.kind_of(token) != ids.SONG:
        artist, genres, path = _seed(token)
        return (None if artist.lower() in COMPILATION_FOLDERS else artist), genres, path
    path = ids.song_path(token)
    row = fetch_one("""SELECT folder_artist, album_dir, coalesce(nullif(primary_artist, ''), nullif(artist, ''), folder_artist) AS who,
                              coalesce(genres, '{}') AS genres FROM tracks WHERE path = %(p)s""", {"p": path}) if path else None
    if not row:
        raise ApiError(ERR_NOT_FOUND, "No artist, album or song with that id.")
    genres = row["genres"]
    if not genres:
        genres = (fetch_one("""SELECT coalesce(array_agg(DISTINCT g), '{}') AS g FROM tracks, unnest(genres) g
                               WHERE primary_artist = %(a)s OR folder_artist = %(a)s""", {"a": row["who"]}) or {}).get("g") or []
    if not genres:
        genres = (fetch_one("""SELECT coalesce(array_agg(DISTINCT g), '{}') AS g FROM tracks, unnest(genres) g
                               WHERE folder_artist = %(f)s AND album_dir = %(d)s""",
                            {"f": row["folder_artist"], "d": row["album_dir"]}) or {}).get("g") or []
    who = None if row["who"].lower() in COMPILATION_FOLDERS else row["who"]
    return who, genres, path


def _similar_songs(params, user) -> list[dict]:
    """A shuffled mix for an artist, album or song id: SAME_ARTIST_SHARE by that
    artist, the rest by other artists, those sharing the most genres with the seed
    first (random among equals), at most PER_ARTIST each; random when there is no genre."""
    token = params.get("id") or ""
    if not token:
        raise ApiError(ERR_MISSING_PARAM, "Required parameter 'id' is missing.")
    artist, genres, seed_path = _mix_seed(token)
    count = _int(params, "count", 50, 500)
    sql = {"uid": user["id"], "a": artist or "", "g": genres, "seed": seed_path or "",
           "own": max(1, int(count * SAME_ARTIST_SHARE)), "per": PER_ARTIST}
    rows = fetch_all(
        f"""SELECT {SONG_COLUMNS} FROM tracks t
            WHERE (t.primary_artist = %(a)s OR t.folder_artist = %(a)s) AND t.path <> %(seed)s
            ORDER BY random() LIMIT %(own)s""", sql) if artist else []
    sql["rest"] = count - len(rows)
    match, shared = ("t.genres && %(g)s::text[]", "cardinality(ARRAY(SELECT unnest(t.genres) INTERSECT SELECT unnest(%(g)s::text[])))") \
        if genres else ("TRUE", "0")
    # Pick the paths on the bare table first; the full song columns only for the chosen few.
    rows += fetch_all(
        f"""WITH pick AS (
              SELECT path, shared FROM (
                SELECT t.path, {shared} AS shared,
                       row_number() OVER (PARTITION BY coalesce(nullif(t.primary_artist, ''), t.folder_artist)
                                          ORDER BY random()) AS nth
                FROM tracks t
                WHERE {match} AND t.path <> %(seed)s
                  AND t.folder_artist <> %(a)s AND coalesce(t.primary_artist, '') <> %(a)s) s
              WHERE nth <= %(per)s
              ORDER BY shared DESC, random() LIMIT %(rest)s)
            SELECT {SONG_COLUMNS} FROM pick JOIN tracks t ON t.path = pick.path""", sql)
    random.shuffle(rows)
    return [song_tree(r) for r in rows]


def get_similar_songs(params, user) -> dict:
    """getSimilarSongs."""
    return {"similarSongs": {"song": _similar_songs(params, user)}}


def get_similar_songs2(params, user) -> dict:
    """getSimilarSongs2."""
    return {"similarSongs2": {"song": _similar_songs(params, user)}}
