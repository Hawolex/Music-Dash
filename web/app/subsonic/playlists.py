"""Playlists over the Subsonic API, backed by the web app's own playlists.

A Subsonic playlist is one of the user's playlists, or one shared with them to
work on together (playlistshare.py); its entries resolve to the current best
copy of each song exactly as on the web (playlists.RESOLVED_ITEMS /
_resolved_tracks). Public lists of others are listed too (`public` true), to
play only: changing them is error 50. The people in a shared list may change
its songs; renaming it and `public` (both ignored for them) and deleting it
(error 50) are its owner's. getPlaylists and getPlaylist read; createPlaylist,
updatePlaylist and deletePlaylist write through the same tables, each in one
read-write transaction. A smart playlist (smartrules.py) is listed and played
like any other, filled first when it is stale; its songs cannot be changed
from an app (error 50), only renamed and made public by its owner.
"""
from ..db import fetch_all, fetch_one, write_tx
from .. import smartrules
from ..sqlparts import by_name
from ..playlists import LIST_TOTALS, MAX_ITEMS, VIEW_FROM, VISIBLE, _items, _resolved_tracks, _rewrite
from . import ids
from .models import iso, song_tree
from .respond import ApiError, ERR_MISSING_PARAM, ERR_NOT_AUTHORIZED, ERR_NOT_FOUND


def _pid(params, key: str = "id") -> int:
    """A playlist id parameter as an int, or a Subsonic error."""
    try:
        return int(params.get(key))
    except (TypeError, ValueError):
        raise ApiError(ERR_MISSING_PARAM, f"Required parameter '{key}' is missing.")


def _owned(pid: int, user, owner_only: bool = False, edit: bool = False, songs: bool = False) -> dict:
    """The playlist header (with `owner`, `mine`, `can_edit`, `public`) when the
    user may see it (theirs, shared with them, or public), else a not-found
    error. Error 50 with `owner_only` for anyone but the owner, with `edit`
    for someone who sees it only because it is public, and with `songs` for a
    smart playlist."""
    row = fetch_one(
        f"""SELECT p.id, p.name, p.user_id, p.created_at, p.updated_at, o.name AS owner, p.public, p.rules,
                   (p.user_id = %(uid)s) AS mine, (p.user_id = %(uid)s OR m.user_id IS NOT NULL) AS can_edit
            FROM {VIEW_FROM} WHERE p.id = %(id)s AND {VISIBLE}""", {"id": pid, "uid": user["id"]})
    if not row:
        raise ApiError(ERR_NOT_FOUND, "Playlist not found.")
    if owner_only and not row["mine"]:
        raise ApiError(ERR_NOT_AUTHORIZED, f"Only {row['owner']}, who made this playlist, can delete it.")
    if edit and not row["can_edit"]:
        raise ApiError(ERR_NOT_AUTHORIZED, f"This is {row['owner']}'s public playlist: it can be played, not changed.")
    if songs and row["rules"] is not None:
        raise ApiError(ERR_NOT_AUTHORIZED, "This is a smart playlist: its rules choose the songs. Change them in Music Dash.")
    return row


def _header(row: dict, owner: str, songs: list[dict]) -> dict:
    """A <playlist> node for a header row and its resolved songs."""
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "owner": owner,
        "public": bool(row.get("public")),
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
    """The user's playlists, the ones shared with them and the public ones, with song count and length."""
    rows = fetch_all(
        f"""SELECT p.id, p.name, p.created_at, p.updated_at, o.name AS owner, p.public,
                   s.tracks, s.seconds
            FROM {VIEW_FROM} {LIST_TOTALS}
            WHERE {VISIBLE} ORDER BY {by_name('p.name')}, p.id""", {"uid": user["id"]})
    out = [{"id": str(r["id"]), "name": r["name"], "owner": r["owner"], "public": r["public"],
            "songCount": r["tracks"], "duration": int(r["seconds"] or 0),
            "created": iso(r["created_at"]), "changed": iso(r["updated_at"])} for r in rows]
    return {"playlists": {"playlist": out}}


def get_playlist(params, user) -> dict:
    """One playlist with its songs in order."""
    pid = _pid(params)
    row = _owned(pid, user)
    if smartrules.refresh_if_stale(row):
        row = _owned(pid, user)
    songs = _song_nodes(pid)
    return {"playlist": {**_header(row, row["owner"], songs), "entry": songs}}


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
            _owned(pid, user, edit=True, songs=True)
            conn.execute("DELETE FROM playlist_items WHERE playlist_id = %(id)s", {"id": pid})
            _insert(conn, pid, 0, paths)
        else:
            name = (params.get("name") or "New playlist").strip() or "New playlist"
            pid = conn.execute("INSERT INTO playlists (name, user_id) VALUES (%(n)s, %(uid)s) RETURNING id",
                               {"n": name[:200], "uid": user["id"]}).fetchone()["id"]
            _insert(conn, pid, 0, paths)
    return get_playlist({"id": str(pid)}, user)


def update_playlist(params, user) -> dict:
    """Rename a playlist, make it public or not (`public`), and/or add
    (songIdToAdd) and remove (songIndexToRemove) songs."""
    pid = _pid(params, "playlistId")
    head = _owned(pid, user, edit=True)
    # Renaming and `public` are the owner's; apps send them along with song
    # changes, so for someone else in a shared list they are left out, not an error.
    name = params.get("name") if head["mine"] else None
    public = params.get("public") if head["mine"] else None
    add = [p for p in (ids.song_path(s) for s in params.getlist("songIdToAdd")) if p]
    remove = set()
    for idx in params.getlist("songIndexToRemove"):
        try:
            remove.add(int(idx))
        except (TypeError, ValueError):
            pass
    if (add or remove) and head["rules"] is not None:
        _owned(pid, user, songs=True)   # error 50: a smart list's songs come from its rules
    with write_tx() as conn:
        if public is not None:
            conn.execute("UPDATE playlists SET public = %(p)s, updated_at = now() WHERE id = %(id)s",
                         {"p": public.strip().lower() in ("true", "1"), "id": pid})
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
    """Delete one of the user's playlists (not one shared with them: error 50)."""
    pid = _pid(params)
    _owned(pid, user, owner_only=True)
    with write_tx() as conn:
        conn.execute("DELETE FROM playlists WHERE id = %(id)s", {"id": pid})
    return {}
