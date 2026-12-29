"""Playlists over the Subsonic API, backed by the web app's own playlists.

A Subsonic playlist is one of the user's playlists; its entries resolve to the
current best copy of each song exactly as on the web (playlists.RESOLVED_ITEMS /
_resolved_tracks). getPlaylists and getPlaylist read; createPlaylist,
updatePlaylist and deletePlaylist write through the same tables, each in one
read-write transaction.
"""
from ..db import fetch_all, fetch_one, write_tx
from ..playlists import MAX_ITEMS, _items, _resolved_tracks, _rewrite, RESOLVED_ITEMS
from . import ids
from .models import iso, song_tree
from .respond import ApiError, ERR_MISSING_PARAM, ERR_NOT_FOUND


def _pid(params, key: str = "id") -> int:
    """A playlist id parameter as an int, or a Subsonic error."""
    try:
        return int(params.get(key))
    except (TypeError, ValueError):
        raise ApiError(ERR_MISSING_PARAM, f"Required parameter '{key}' is missing.")


def _owned(pid: int, user) -> dict:
    """The user's playlist header, or a not-found error (also for another user's)."""
    row = fetch_one(
        """SELECT p.id, p.name, p.user_id, p.created_at, p.updated_at FROM playlists p
           WHERE p.id = %(id)s AND p.user_id = %(uid)s""", {"id": pid, "uid": user["id"]})
    if not row:
        raise ApiError(ERR_NOT_FOUND, "Playlist not found.")
    return row


def _header(row: dict, owner: str, songs: list[dict]) -> dict:
    """A <playlist> node for a header row and its resolved songs."""
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "owner": owner,
        "public": False,
        "songCount": len(songs),
        "duration": sum(s.get("duration") or 0 for s in songs),
        "created": iso(row["created_at"]),
        "changed": iso(row["updated_at"]),
    }


def _song_nodes(pid: int) -> list[dict]:
    """The playlist's available songs in order, as <song> nodes."""
    return [song_tree(r) for r in _resolved_tracks(pid)]


def _paths_to_items(paths: list[str]) -> list[dict]:
    """Rows (path, norm_artist, norm_title) for library paths, keeping the given order and dropping unknowns."""
    rows = fetch_all("SELECT path, norm_artist, norm_title FROM tracks WHERE path = ANY(%(p)s)", {"p": paths})
    known = {r["path"]: r for r in rows}
    return [known[p] for p in paths if p in known]


def _song_paths(params) -> list[str]:
    """The library paths behind the songId parameters (unreadable ids dropped)."""
    return [p for p in (ids.song_path(sid) for sid in params.getlist("songId")) if p]


def get_playlists(params, user) -> dict:
    """The user's playlists with song count and length."""
    rows = fetch_all(
        f"""SELECT p.id, p.name, p.created_at, p.updated_at,
                   count(t.path) AS tracks, coalesce(sum(t.length_s), 0) AS seconds
            FROM playlists p
            LEFT JOIN ({RESOLVED_ITEMS}) r ON r.playlist_id = p.id
            LEFT JOIN tracks t ON t.path = r.path
            WHERE p.user_id = %(uid)s GROUP BY p.id ORDER BY lower(p.name), p.id""", {"uid": user["id"]})
    out = [{"id": str(r["id"]), "name": r["name"], "owner": user["name"], "public": False,
            "songCount": r["tracks"], "duration": int(r["seconds"] or 0),
            "created": iso(r["created_at"]), "changed": iso(r["updated_at"])} for r in rows]
    return {"playlists": {"playlist": out}}


def get_playlist(params, user) -> dict:
    """One playlist with its songs in order."""
    pid = _pid(params)
    row = _owned(pid, user)
    songs = _song_nodes(pid)
    return {"playlist": {**_header(row, user["name"], songs), "entry": songs}}


def _insert(conn, pid: int, start: int, paths: list[str]) -> None:
    """Append the given library paths to a playlist, numbered from `start`."""
    items = _paths_to_items(paths)
    if not items:
        return
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO playlist_items (playlist_id, position, ref, norm_artist, norm_title)
               VALUES (%(id)s, %(pos)s, %(ref)s, %(a)s, %(t)s)""",
            [{"id": pid, "pos": start + n, "ref": r["path"], "a": r["norm_artist"], "t": r["norm_title"]}
             for n, r in enumerate(items)])
    conn.execute("UPDATE playlists SET updated_at = now() WHERE id = %(id)s", {"id": pid})


def create_playlist(params, user) -> dict:
    """Create a playlist (name + songIds), or replace the songs of playlistId."""
    paths = _song_paths(params)[:MAX_ITEMS]
    existing = params.get("playlistId")
    with write_tx() as conn:
        if existing is not None:
            pid = _pid(params, "playlistId")
            _owned(pid, user)
            conn.execute("DELETE FROM playlist_items WHERE playlist_id = %(id)s", {"id": pid})
            _insert(conn, pid, 0, paths)
        else:
            name = (params.get("name") or "New playlist").strip() or "New playlist"
            pid = conn.execute("INSERT INTO playlists (name, user_id) VALUES (%(n)s, %(uid)s) RETURNING id",
                               {"n": name[:200], "uid": user["id"]}).fetchone()["id"]
            _insert(conn, pid, 0, paths)
    return get_playlist({"id": str(pid)}, user)


def update_playlist(params, user) -> dict:
    """Rename a playlist and/or add (songIdToAdd) and remove (songIndexToRemove) songs."""
    pid = _pid(params, "playlistId")
    _owned(pid, user)
    name = params.get("name")
    add = [p for p in (ids.song_path(s) for s in params.getlist("songIdToAdd")) if p]
    remove = set()
    for idx in params.getlist("songIndexToRemove"):
        try:
            remove.add(int(idx))
        except (TypeError, ValueError):
            pass
    with write_tx() as conn:
        if name is not None and name.strip():
            conn.execute("UPDATE playlists SET name = %(n)s, updated_at = now() WHERE id = %(id)s",
                         {"n": name.strip()[:200], "id": pid})
        if remove:
            items = _items(conn, pid)
            keep = [it for it in items if it["position"] not in remove]
            if len(keep) != len(items):
                _rewrite(conn, pid, keep)
        if add:
            items = _items(conn, pid)
            start = (max((it["position"] for it in items), default=-1)) + 1
            _insert(conn, pid, start, add[:MAX_ITEMS])
    return {}


def delete_playlist(params, user) -> dict:
    """Delete one of the user's playlists."""
    pid = _pid(params)
    _owned(pid, user)
    with write_tx() as conn:
        conn.execute("DELETE FROM playlists WHERE id = %(id)s", {"id": pid})
    return {}
