"""Stable Subsonic ids for the library's songs, albums and artists.

Subsonic clients remember an id and ask for it again later, so an id has to be
stable and reversible. The library has no numeric ids for songs, albums or
artists: a song is a file path, an album is "folder_artist/album_dir" and an
artist is a folder name. Each is packed into a short, opaque, URL-safe token
with a one-letter kind prefix, so the client only ever sees and returns the
token. Playlists already have a numeric id and keep it (prefix "p"); so do
podcasts ("c", a channel) and their episodes ("e").
"""
import base64

# One-letter kind markers, so an id says what it points at without a lookup.
SONG, ALBUM, ARTIST, PLAYLIST, PODCAST, EPISODE = "t", "a", "r", "p", "c", "e"


def _pack(kind: str, value: str) -> str:
    """kind + the value as URL-safe base64 without padding (so it is safe in a query)."""
    raw = base64.urlsafe_b64encode(value.encode("utf-8")).decode("ascii").rstrip("=")
    return kind + raw


def _unpack(kind: str, token: str) -> str | None:
    """The value behind a token of this kind, or None when it is the wrong kind or malformed."""
    if not token or token[0] != kind:
        return None
    body = token[1:]
    try:
        pad = "=" * (-len(body) % 4)
        return base64.urlsafe_b64decode(body + pad).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None


def song_id(path: str) -> str:
    """The id for a song, from its library path."""
    return _pack(SONG, path)


def song_path(token: str) -> str | None:
    """The library path behind a song id, or None."""
    return _unpack(SONG, token)


def album_id(folder_artist: str, album_dir: str) -> str:
    """The id for an album folder (folder_artist + album_dir)."""
    return _pack(ALBUM, folder_artist + "\x00" + album_dir)


def album_parts(token: str) -> tuple[str, str] | None:
    """(folder_artist, album_dir) behind an album id, or None."""
    value = _unpack(ALBUM, token)
    if value is None or "\x00" not in value:
        return None
    artist, _, album_dir = value.partition("\x00")
    return artist, album_dir


def artist_id(folder_artist: str) -> str:
    """The id for an artist folder."""
    return _pack(ARTIST, folder_artist)


def artist_name(token: str) -> str | None:
    """The folder_artist behind an artist id, or None."""
    return _unpack(ARTIST, token)


def kind_of(token: str) -> str:
    """The first-letter kind marker of an id ("" for an empty token)."""
    return token[0] if token else ""


def podcast_id(number: int) -> str:
    """The id for a podcast (channel), from its row id."""
    return f"{PODCAST}{int(number)}"


def episode_id(number: int) -> str:
    """The id for a podcast episode, from its row id."""
    return f"{EPISODE}{int(number)}"


def number(kind: str, token: str) -> int | None:
    """The row id behind a numeric id of this kind ("c12" -> 12), or None."""
    if not token or token[0] != kind or not token[1:].isdigit():
        return None
    return int(token[1:])
