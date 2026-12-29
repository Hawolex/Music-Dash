"""Turn library rows into Subsonic tree nodes (songs, albums, artists).

Every endpoint describes a song the same way, so the shared column list
(SONG_COLUMNS, built on the library's TRACK_COLUMNS plus this user's star and
rating) and the `song_tree` converter live here. Albums and artists have their
own small shapes, built where they are queried.
"""
from datetime import datetime, timezone

from ..sqlparts import TRACK_COLUMNS
from .. import genres
from . import ids

# Extension -> Subsonic contentType.
CONTENT_TYPE = {"mp3": "audio/mpeg", "flac": "audio/flac", "m4a": "audio/mp4"}

# This user's star time and rating for a track (joined in by %(uid)s), so a
# song node can carry `starred` and `userRating`.
STARRED_AT = ("(SELECT f.created_at FROM favorites f "
              "WHERE f.user_id = %(uid)s AND f.kind = 'track' AND f.ref = t.path)")
USER_RATING = "(SELECT r.rating FROM ratings r WHERE r.user_id = %(uid)s AND r.path = t.path)"

# The columns every song query selects (TRACK_COLUMNS plus the two above).
SONG_COLUMNS = f"{TRACK_COLUMNS}, t.genres AS genre_keys, {STARRED_AT} AS starred_at, {USER_RATING} AS user_rating"


def iso(value) -> str | None:
    """A timestamp as ISO 8601 with a Z, or None. Subsonic sends `created`/`starred` this way."""
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def song_tree(row: dict) -> dict:
    """One song as a Subsonic <song>/<child> node, from a SONG_COLUMNS row."""
    album_id = ids.album_id(row["folder_artist"], row["album_dir"])
    return {
        "id": ids.song_id(row["path"]),
        "parent": album_id,
        "isDir": False,
        "isVideo": False,
        "type": "music",
        "title": row["title"],
        "album": row["album"] or row["album_dir"] or None,
        "artist": row["artist"],
        "albumId": album_id,
        "artistId": ids.artist_id(row["folder_artist"]),
        # The song's own cover, as the web player shows it: in a "Mix" folder of
        # singles every song has its own sleeve, not the folder's first one.
        "coverArt": ids.song_id(row["path"]),
        "track": row["track"],
        "discNumber": row["disc"],
        "year": row["year"],
        # The tag split and tidied (genres.py): "genre" the first, "genres" all (OpenSubsonic).
        "genre": (names[0] if (names := genres.labels(row.get("genre_keys"))) else None),
        "genres": [{"name": n} for n in names],
        "size": row["size_bytes"],
        "contentType": CONTENT_TYPE.get(row["ext"]),
        "suffix": row["ext"],
        "duration": int(row["length_s"] or 0),
        "bitRate": row["bitrate_kbps"] or None,
        "samplingRate": row["sample_rate"] or None,
        "bitDepth": row["bits_per_sample"] or None,
        "channelCount": row["channels"] or None,
        "path": row["path"],
        "created": iso(row["mtime"]),
        "starred": iso(row.get("starred_at")),
        "userRating": row.get("user_rating") or None,
    }
