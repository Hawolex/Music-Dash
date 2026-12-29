"""Album and artist shapes shared by the browse and list endpoints.

A library album is a (folder_artist, album_dir) group of tracks; a library
artist is a top-level folder (the `artists` table). ALBUM_SELECT groups tracks
into albums with everything an <album> node needs (the caller adds the WHERE,
GROUP BY tail and ORDER/LIMIT), and the two converters turn a row into a node.
Loose singles (album_dir "Mix") are not albums and are left out of album lists.
"""
from ..sqlparts import YEAR
from .. import genres
from . import ids
from .models import iso

# Albums are every folder but the singles bucket.
ALBUM_WHERE_BASE = "t.album_dir NOT IN ('Mix', '')"

# A grouped album row with title, year, counts, cover and this user's star time.
# The caller appends: WHERE (AND ALBUM_WHERE_BASE), GROUP BY, ORDER BY, LIMIT.
ALBUM_SELECT = f"""
    SELECT t.folder_artist AS artist, t.album_dir AS dir,
           mode() WITHIN GROUP (ORDER BY NULLIF(t.album, '')) AS album,
           max({YEAR}) AS year,
           count(*) AS songs, sum(t.length_s) AS seconds, max(t.mtime) AS created,
           mode() WITHIN GROUP (ORDER BY t.genres[1]) AS genre_key,
           (array_agg(DISTINCT t.genres[1]) FILTER (WHERE cardinality(t.genres) > 0))[1:5] AS genre_keys,
           (SELECT fa.created_at FROM favorites fa
              WHERE fa.user_id = %(uid)s AND fa.kind = 'album'
                AND fa.ref = t.folder_artist || '/' || t.album_dir) AS starred_at
    FROM tracks t"""

# This user's star time for an artist folder, as a scalar sub-select on `a.folder_artist`.
ARTIST_STARRED_AT = ("(SELECT fa.created_at FROM favorites fa "
                     "WHERE fa.user_id = %(uid)s AND fa.kind = 'artist' AND fa.ref = a.folder_artist)")


def album_tree(row: dict) -> dict:
    """One album row (from ALBUM_SELECT) as a Subsonic <album> node."""
    album_id = ids.album_id(row["artist"], row["dir"])
    return {
        "id": album_id,
        "name": row["album"] or row["dir"],
        "artist": row["artist"],
        "artistId": ids.artist_id(row["artist"]),
        "coverArt": album_id,
        "songCount": row["songs"],
        "duration": int(row["seconds"] or 0),
        "created": iso(row["created"]),
        "year": row["year"],
        # Its songs' most common first genre, and the first genres of its songs (genres.py).
        "genre": genres.label(row["genre_key"]) if row.get("genre_key") else None,
        "genres": [{"name": n} for n in dict.fromkeys(genres.labels(([row["genre_key"]] if row.get("genre_key") else []) + (row.get("genre_keys") or [])))],
        "starred": iso(row.get("starred_at")),
    }


def artist_tree(row: dict) -> dict:
    """One artist row (name, albums, starred_at) as a Subsonic <artist> node."""
    artist_id = ids.artist_id(row["name"])
    return {
        "id": artist_id,
        "name": row["name"],
        "coverArt": artist_id,
        "albumCount": row.get("albums") or 0,
        "starred": iso(row.get("starred_at")),
    }
