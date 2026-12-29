"""Browsing: music folders, the artist index, one artist, one album, one song.

These answer the tree the Subsonic file browser walks: getMusicFolders ->
getIndexes/getArtists -> getArtist -> getAlbum -> song. getMusicDirectory is the
same walk for clients that use the older id-based directory calls. Each handler
takes the request params and the signed-in user and returns a payload tree.
"""
from ..db import fetch_all, fetch_one
from ..sqlparts import GENRE_COUNTS, YEAR
from . import ids
from .catalog import ALBUM_SELECT, ALBUM_WHERE_BASE, ARTIST_STARRED_AT, album_tree, artist_tree
from .models import SONG_COLUMNS, song_tree
from .respond import ApiError, ERR_MISSING_PARAM, ERR_NOT_FOUND

# Articles the index ignores when sorting and grouping artist names.
IGNORED_ARTICLES = "The El La Los Las Le Les"


def _require_id(params) -> str:
    """The `id` query parameter, or a Subsonic "missing parameter" error."""
    value = params.get("id")
    if not value:
        raise ApiError(ERR_MISSING_PARAM, "Required parameter 'id' is missing.")
    return value


def _index_letter(name: str) -> str:
    """The index bucket a name falls in: its first letter upper-cased, else '#'."""
    first = (name or "").strip()
    if first.lower().startswith("the ") and len(first) > 4:
        first = first[4:]
    c = first[:1].upper()
    return c if c.isalpha() else "#"


def _artist_rows(uid: int) -> list[dict]:
    """Every artist folder with its album count and this user's star time, by name."""
    return fetch_all(
        f"""SELECT a.folder_artist AS name, a.albums, {ARTIST_STARRED_AT} AS starred_at
            FROM artists a ORDER BY lower(a.folder_artist)""", {"uid": uid})


def _indexes(uid: int) -> list[dict]:
    """The artist index as Subsonic <index> buckets ([{"name": "A", "artist": [...]}])."""
    buckets: dict[str, list[dict]] = {}
    for row in _artist_rows(uid):
        buckets.setdefault(_index_letter(row["name"]), []).append(artist_tree(row))
    return [{"name": letter, "artist": buckets[letter]} for letter in sorted(buckets)]


def get_music_folders(params, user) -> dict:
    """The one music folder this server has."""
    return {"musicFolders": {"musicFolder": [{"id": 0, "name": "Music"}]}}


def get_indexes(params, user) -> dict:
    """The artist index (legacy getIndexes: same buckets as getArtists)."""
    return {"indexes": {"ignoredArticles": IGNORED_ARTICLES, "index": _indexes(user["id"])}}


def get_artists(params, user) -> dict:
    """The artist index (getArtists)."""
    return {"artists": {"ignoredArticles": IGNORED_ARTICLES, "index": _indexes(user["id"])}}


def get_genres(params, user) -> dict:
    """Every genre with its song and album counts."""
    rows = fetch_all(GENRE_COUNTS.format(where="TRUE") + " LIMIT 2000")
    genres = [{"_value": r["genre"], "songCount": r["tracks"], "albumCount": 0} for r in rows]
    return {"genres": {"genre": genres}}


def _artist_albums(uid: int, name: str) -> list[dict]:
    """One artist's albums, newest year first, as <album> nodes."""
    rows = fetch_all(
        f"""{ALBUM_SELECT} WHERE t.folder_artist = %(a)s AND {ALBUM_WHERE_BASE}
            GROUP BY t.folder_artist, t.album_dir
            ORDER BY max({YEAR}) DESC NULLS LAST, lower(mode() WITHIN GROUP (ORDER BY NULLIF(t.album, '')))""",
        {"uid": uid, "a": name})
    return [album_tree(r) for r in rows]


def get_artist(params, user) -> dict:
    """One artist with its albums."""
    name = ids.artist_name(_require_id(params))
    if name is None or not fetch_one("SELECT 1 FROM artists WHERE folder_artist = %(a)s", {"a": name}):
        raise ApiError(ERR_NOT_FOUND, "Artist not found.")
    row = fetch_one(
        f"""SELECT a.folder_artist AS name, a.albums, {ARTIST_STARRED_AT} AS starred_at
            FROM artists a WHERE a.folder_artist = %(a)s""", {"uid": user["id"], "a": name})
    albums = _artist_albums(user["id"], name)
    return {"artist": {**artist_tree(row), "album": albums}}


def _album_songs(uid: int, name: str, album_dir: str) -> list[dict]:
    """One album's songs in disc/track order, as <song> nodes."""
    rows = fetch_all(
        f"""SELECT {SONG_COLUMNS} FROM tracks t
            WHERE t.folder_artist = %(a)s AND t.album_dir = %(d)s
            ORDER BY disc NULLS FIRST, track NULLS LAST, t.filename""",
        {"uid": uid, "a": name, "d": album_dir})
    return [song_tree(r) for r in rows]


def _album_header(uid: int, name: str, album_dir: str) -> dict | None:
    """The <album> node for one folder, or None when the folder has no tracks."""
    rows = fetch_all(
        f"""{ALBUM_SELECT} WHERE t.folder_artist = %(a)s AND t.album_dir = %(d)s
            GROUP BY t.folder_artist, t.album_dir""",
        {"uid": uid, "a": name, "d": album_dir})
    return album_tree(rows[0]) if rows else None


def get_album(params, user) -> dict:
    """One album with its songs."""
    parts = ids.album_parts(_require_id(params))
    if parts is None:
        raise ApiError(ERR_NOT_FOUND, "Album not found.")
    header = _album_header(user["id"], *parts)
    if header is None:
        raise ApiError(ERR_NOT_FOUND, "Album not found.")
    return {"album": {**header, "song": _album_songs(user["id"], *parts)}}


def get_song(params, user) -> dict:
    """One song."""
    path = ids.song_path(_require_id(params))
    row = fetch_one(f"SELECT {SONG_COLUMNS} FROM tracks t WHERE t.path = %(p)s",
                    {"uid": user["id"], "p": path}) if path else None
    if not row:
        raise ApiError(ERR_NOT_FOUND, "Song not found.")
    return {"song": song_tree(row)}


def get_music_directory(params, user) -> dict:
    """Legacy directory walk: an artist id lists its albums, an album id its songs."""
    token = _require_id(params)
    kind = ids.kind_of(token)
    if kind == ids.ARTIST:
        name = ids.artist_name(token)
        if name is None:
            raise ApiError(ERR_NOT_FOUND, "Not found.")
        children = [{**a, "isDir": True, "parent": token} for a in _artist_albums(user["id"], name)]
        return {"directory": {"id": token, "name": name, "child": children}}
    if kind == ids.ALBUM:
        parts = ids.album_parts(token)
        header = _album_header(user["id"], *parts) if parts else None
        if header is None:
            raise ApiError(ERR_NOT_FOUND, "Not found.")
        return {"directory": {"id": token, "name": header["name"], "parent": ids.artist_id(parts[0]),
                              "child": _album_songs(user["id"], *parts)}}
    raise ApiError(ERR_NOT_FOUND, "Not found.")
