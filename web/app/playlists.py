"""Playlists: named, ordered lists of songs, playable here and synced to the iPod.

An item is stored like a starred track (see favorites.py): the library path at
the time it was added plus its normalised artist + title. When the organiser
moves or renames the file, the item resolves to the same path if it still
exists, else to the best copy of the same song (duplicates ranking).

  GET    /api/playlists                 all lists with song count and length
  POST   /api/playlists                 {name} -> new list
  PATCH  /api/playlists/{id}            {name?, ipod?, devices?}
  DELETE /api/playlists/{id}
  GET    /api/playlists/{id}            the list with its resolved tracks in order
  POST   /api/playlists/{id}/tracks     {paths} -> appended (exact duplicates skipped)
  DELETE /api/playlists/{id}/tracks     {positions} -> removed
  POST   /api/playlists/{id}/order      {positions: old positions in the new order}
  GET    /api/playlists/{id}.m3u        extended M3U download

A smart playlist (`rules` set) fills itself from its rules (smartrules.py,
smartlists.py): its songs cannot be added, removed or moved by hand (409).

Every playlist belongs to the user who made it (the owner). The owner may share
it to work on together (playlistshare.py): the people in it see it in their own
list and may add, remove and reorder songs; only the owner renames or deletes
it. The owner may also make it public: everyone on the server then sees and
plays it, without changing it (`can_edit` false). Any other id is a 404 here. Each person keeps their own iPod choice for
a shared list (`ipod`, `devices`: the owner's on the playlist, a member's on
their playlist_members row), so the iPod sync works the same for all of them. Writes go through one READ WRITE
transaction each (the web role is read-only by default; see
db/sql/web_role.sql for the grants on these tables).
"""
import urllib.parse

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from .auth import require_user
from .db import fetch_all, fetch_one, write_tx
from .ipod import hash58
from .dupes import QUALITY
from .sqlparts import TRACK_COLUMNS, by_name
from .guards import Nothing, json_only
from . import smartrules

router = APIRouter()

MAX_ITEMS = 20000  # per playlist; an iPod classic holds ~40k songs in all

# Every item of a playlist resolved to a current file (path NULL when the song
# is gone): the same path if it still exists, else the best copy of the song.
RESOLVED_ITEMS = f"""
    SELECT i.playlist_id, i.position, i.ref, r.path
    FROM playlist_items i
    LEFT JOIN LATERAL (
        SELECT t.path FROM tracks t
        WHERE t.path = i.ref
           OR (t.norm_artist = i.norm_artist AND t.norm_title = i.norm_title AND i.norm_title <> '')
        ORDER BY (t.path = i.ref) DESC, {QUALITY}
        LIMIT 1) r ON true"""

# One playlist's totals (alias s): songs stored (items) and available (tracks),
# length and size. Joined LATERAL per visible playlist, so only those lists' songs
# are looked up: resolving every list's songs and then dropping the others cost
# ~140 ms on 1,700 stored songs, even for a user with no list of their own.
LIST_TOTALS = f"""CROSS JOIN LATERAL (
    SELECT count(r.position) AS items, count(t.path) AS tracks,
           coalesce(sum(t.length_s), 0) AS seconds, coalesce(sum(t.size_bytes), 0) AS bytes
    FROM ({RESOLVED_ITEMS} WHERE i.playlist_id = p.id) r
    LEFT JOIN tracks t ON t.path = r.path) s"""

# The iPods a playlist is aimed at (GUIDs); empty = every iPod.
DEVICES_SUB = "(SELECT coalesce(array_agg(d.guid ORDER BY d.guid), '{}'::text[]) FROM playlist_devices d WHERE d.playlist_id = p.id)"


# The people a playlist is shared with, as [{id, name}] by name.
MEMBERS_SUB = """(SELECT coalesce(json_agg(json_build_object('id', u.id, 'name', u.name) ORDER BY lower(u.name)), '[]'::json)
                  FROM playlist_members pm JOIN users u ON u.id = pm.user_id WHERE pm.playlist_id = p.id)"""

# A playlist as one viewer (%(uid)s) sees it: its owner's name, whether it is
# the viewer's own (`mine`), whether they may change its songs (`can_edit`: the
# owner and the people it is shared with; not someone who sees it only because
# it is public), the viewer's own iPod choice for it and who is in it.
VIEW_COLUMNS = f"""p.id, p.name, p.user_id, p.created_at, p.updated_at, o.name AS owner, p.public, p.rules, p.rules_at,
    (p.user_id = %(uid)s) AS mine, (p.user_id = %(uid)s OR m.user_id IS NOT NULL) AS can_edit,
    CASE WHEN p.user_id = %(uid)s THEN p.ipod ELSE coalesce(m.ipod, false) END AS ipod,
    CASE WHEN p.user_id = %(uid)s THEN {DEVICES_SUB} ELSE coalesce(m.devices, '{{}}') END AS devices,
    {MEMBERS_SUB} AS members"""
VIEW_FROM = """playlists p JOIN users o ON o.id = p.user_id
    LEFT JOIN playlist_members m ON m.playlist_id = p.id AND m.user_id = %(uid)s"""
# The viewer owns the list, is in it, or it is public.
VISIBLE = "(p.user_id = %(uid)s OR m.user_id IS NOT NULL OR p.public)"


def _need(pid: int, user: dict, owner_for: str = "", edit: bool = False, songs: bool = False) -> dict:
    """The playlist header as this user sees it (VIEW_COLUMNS), or 404 when they
    may not see it. With `owner_for` ("rename", "delete" ...) only the owner may
    go on; with `edit` only the owner and the people it is shared with (someone
    who sees it because it is public gets 403). With `songs` (adding, removing,
    moving songs) a smart playlist is refused too: its rules choose its songs."""
    row = fetch_one(f"SELECT {VIEW_COLUMNS} FROM {VIEW_FROM} WHERE p.id = %(id)s AND {VISIBLE}",
                    {"id": pid, "uid": user["id"]})
    if not row:
        raise HTTPException(404, "Playlist not found")
    if owner_for and not row["mine"]:
        raise HTTPException(403, f"Only {row['owner']}, who made this playlist, can {owner_for} it.")
    if edit and not row["can_edit"]:
        raise HTTPException(403, f"This is {row['owner']}'s public playlist: you can play it, or make a copy of your own to change.")
    if songs and row["rules"] is not None:
        raise HTTPException(409, "This is a smart playlist: its rules choose the songs. Change the rules instead.")
    return row


def _resolved_tracks(pid: int) -> list[dict]:
    """The playlist's available tracks in order, as TRACK_COLUMNS rows plus `position`."""
    return fetch_all(
        f"""SELECT r.position, {TRACK_COLUMNS}
            FROM ({RESOLVED_ITEMS} WHERE i.playlist_id = %(id)s) r
            JOIN tracks t ON t.path = r.path
            ORDER BY r.position""", {"id": pid})


def _rewrite(conn, pid: int, items: list[dict]) -> None:
    """Replace a playlist's items with `items` (dicts with ref/norm_artist/norm_title/added_at), numbered 0..n-1.

    Delete + insert rather than UPDATE: positions are part of the primary key,
    and shifting them in place would collide row by row.
    """
    conn.execute("DELETE FROM playlist_items WHERE playlist_id = %(id)s", {"id": pid})
    if items:
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO playlist_items (playlist_id, position, ref, norm_artist, norm_title, added_at)
                   VALUES (%(id)s, %(pos)s, %(ref)s, %(a)s, %(t)s, %(at)s)""",
                [{"id": pid, "pos": n, "ref": it["ref"], "a": it["norm_artist"], "t": it["norm_title"],
                  "at": it["added_at"]} for n, it in enumerate(items)])
    conn.execute("UPDATE playlists SET updated_at = now() WHERE id = %(id)s", {"id": pid})


def _items(conn, pid: int) -> list[dict]:
    """The playlist's stored items in order, row-locked (FOR UPDATE) until the caller's transaction ends."""
    return conn.execute(
        """SELECT position, ref, norm_artist, norm_title, added_at FROM playlist_items
           WHERE playlist_id = %(id)s ORDER BY position FOR UPDATE""", {"id": pid}).fetchall()


# --------------------------------------------------------------------------- lists

class NewPlaylist(BaseModel):
    """Body of POST /api/playlists."""
    name: str = Field(min_length=1, max_length=200)


class PlaylistPatch(BaseModel):
    """Body of PATCH /api/playlists/{id}; a field left out (or null) stays as it is."""
    name: str | None = Field(default=None, min_length=1, max_length=200)
    ipod: bool | None = None
    devices: list[str] | None = Field(default=None, max_length=50)   # GUIDs; [] = every iPod
    public: bool | None = None   # everyone on the server sees and plays it (owner only)


@router.get("/api/playlists")
def playlists(user: dict = Depends(require_user)):
    """My playlists and the ones shared with me, with song count (available /
    stored) and total length, by name."""
    rows = fetch_all(
        f"""SELECT {VIEW_COLUMNS}, s.items, s.tracks, s.seconds, s.bytes
            FROM {VIEW_FROM} {LIST_TOTALS}
            WHERE {VISIBLE}
            ORDER BY {by_name('p.name')}, p.id""", {"uid": user["id"]})
    return {"playlists": rows}


@router.post("/api/playlists")
def create(body: NewPlaylist, request: Request, user: dict = Depends(require_user)):
    """Create an empty playlist (mine)."""
    json_only(request)
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "Give the playlist a name.")
    with write_tx() as conn:
        row = conn.execute("""INSERT INTO playlists (name, user_id) VALUES (%(n)s, %(uid)s)
                              RETURNING id, name, ipod, user_id, created_at, updated_at""",
                           {"n": name, "uid": user["id"]}).fetchone()
    return {**row, "devices": [], "owner": user["name"], "mine": True, "can_edit": True, "public": False, "members": [],
            "rules": None, "rules_at": None,
            "items": 0, "tracks": 0, "seconds": 0, "bytes": 0}


@router.patch("/api/playlists/{pid:int}")
def update(pid: int, body: PlaylistPatch, request: Request, user: dict = Depends(require_user)):
    """Rename a playlist or make it public (owner only), switch iPod sync on or off,
    and/or say which of my iPods it goes to (everyone in a shared list for themselves)."""
    json_only(request)
    owner_for = "rename" if body.name is not None else "share" if body.public is not None else ""
    head = _need(pid, user, owner_for=owner_for, edit=body.ipod is not None or body.devices is not None)
    devices = None
    if body.devices is not None:
        try:
            devices = sorted({hash58.normal_guid(g) for g in body.devices})
        except ValueError:
            raise HTTPException(400, "The FireWire GUID must be 16 hex digits.")
    sets, params = [], {"id": pid}
    if body.name is not None:
        if not body.name.strip():
            raise HTTPException(400, "Give the playlist a name.")
        sets.append("name = %(n)s")
        params["n"] = body.name.strip()
    if not head["mine"]:
        # Someone in a shared list: their own iPod choice, on their member row.
        _member_ipod(pid, user, body.ipod, devices)
        return _need(pid, user)
    if body.ipod is not None:
        sets.append("ipod = %(i)s")
        params["i"] = body.ipod
    if body.public is not None:
        sets.append("public = %(pub)s")
        params["pub"] = body.public
    if sets or devices is not None:
        with write_tx() as conn:
            if sets:
                conn.execute(f"UPDATE playlists SET {', '.join(sets)}, updated_at = now() WHERE id = %(id)s", params)
            if devices is not None:
                conn.execute("DELETE FROM playlist_devices WHERE playlist_id = %(id)s", {"id": pid})
                for g in devices:
                    _check_device(conn, g, user)
                    conn.execute("INSERT INTO playlist_devices (playlist_id, guid) VALUES (%(id)s, %(g)s)", {"id": pid, "g": g})
                conn.execute("UPDATE playlists SET updated_at = now() WHERE id = %(id)s", {"id": pid})
    return _need(pid, user)


def _check_device(conn, guid: str, user: dict) -> None:
    """404 unless the iPod is one of the user's (an admin: any known iPod); see devices.require_owned."""
    if not conn.execute("SELECT 1 FROM ipod_devices WHERE guid = %(g)s AND (user_id = %(uid)s OR %(admin)s)",
                        {"g": guid, "uid": user["id"], "admin": bool(user.get("is_admin"))}).fetchone():
        raise HTTPException(404, f"No iPod with GUID {guid} is known here.")


def _member_ipod(pid: int, user: dict, ipod: bool | None, devices: list[str] | None) -> None:
    """Save the iPod choice of someone in a shared list (not its owner) on their member row."""
    if ipod is None and devices is None:
        return
    with write_tx() as conn:
        for g in devices or []:
            _check_device(conn, g, user)
        conn.execute("""UPDATE playlist_members SET ipod = coalesce(%(i)s, ipod), devices = coalesce(%(d)s, devices)
                        WHERE playlist_id = %(id)s AND user_id = %(uid)s""",
                     {"i": ipod, "d": devices, "id": pid, "uid": user["id"]})


@router.delete("/api/playlists/{pid:int}")
def delete(pid: int, request: Request, user: dict = Depends(require_user), _body: Nothing | None = None):
    """Delete a playlist and its items (owner only: someone in a shared list leaves it instead)."""
    json_only(request)
    _need(pid, user, owner_for="delete")
    with write_tx() as conn:
        conn.execute("DELETE FROM playlists WHERE id = %(id)s", {"id": pid})
    return {"id": pid, "deleted": True}


# --------------------------------------------------------------------------- one list

@router.get("/api/playlists/{pid:int}")
def playlist(pid: int, user: dict = Depends(require_user)):
    """One playlist: its tracks in order (TRACK_COLUMNS + position) and items whose song is gone."""
    head = _need(pid, user)
    if smartrules.refresh_if_stale(head):
        head = _need(pid, user)
    tracks = _resolved_tracks(pid)
    missing = fetch_all(
        f"""SELECT position, ref FROM ({RESOLVED_ITEMS} WHERE i.playlist_id = %(id)s) r
            WHERE r.path IS NULL ORDER BY position""", {"id": pid})
    seconds = sum(t["length_s"] or 0 for t in tracks)
    size = sum(t["size_bytes"] or 0 for t in tracks)
    return {**head, "tracks": tracks, "missing": missing, "seconds": seconds, "bytes": size}


class AddTracks(BaseModel):
    """Body of POST /api/playlists/{id}/tracks: the library paths to append."""
    paths: list[str] = Field(min_length=1, max_length=5000)


@router.post("/api/playlists/{pid:int}/tracks")
def add_tracks(pid: int, body: AddTracks, request: Request, user: dict = Depends(require_user)):
    """Append library tracks; a path already in the playlist (or twice in the request) is skipped."""
    json_only(request)
    _need(pid, user, edit=True, songs=True)
    paths = list(dict.fromkeys(p for p in body.paths if p))
    rows = fetch_all("SELECT path, norm_artist, norm_title FROM tracks WHERE path = ANY(%(p)s)", {"p": paths})
    known = {r["path"]: r for r in rows}
    with write_tx() as conn:
        items = _items(conn, pid)
        have = {it["ref"] for it in items}
        new = [known[p] for p in paths if p in known and p not in have]
        if len(items) + len(new) > MAX_ITEMS:
            raise HTTPException(400, f"A playlist holds at most {MAX_ITEMS} songs.")
        if new:
            start = len(items) and max(it["position"] for it in items) + 1
            with conn.cursor() as cur:
                cur.executemany(
                    """INSERT INTO playlist_items (playlist_id, position, ref, norm_artist, norm_title)
                       VALUES (%(id)s, %(pos)s, %(ref)s, %(a)s, %(t)s)""",
                    [{"id": pid, "pos": start + n, "ref": r["path"], "a": r["norm_artist"], "t": r["norm_title"]}
                     for n, r in enumerate(new)])
            conn.execute("UPDATE playlists SET updated_at = now() WHERE id = %(id)s", {"id": pid})
    return {"id": pid, "added": len(new), "skipped": len(paths) - len(new),
            "missing": [p for p in paths if p not in known]}


class Positions(BaseModel):
    """Body of the remove and reorder calls: item positions as the playlist has them now."""
    positions: list[int] = Field(max_length=MAX_ITEMS)


@router.delete("/api/playlists/{pid:int}/tracks")
def remove_tracks(pid: int, body: Positions, request: Request, user: dict = Depends(require_user)):
    """Remove items by position; the rest close up (positions renumbered 0..n-1)."""
    json_only(request)
    _need(pid, user, edit=True, songs=True)
    drop = set(body.positions)
    with write_tx() as conn:
        items = _items(conn, pid)
        keep = [it for it in items if it["position"] not in drop]
        if len(keep) != len(items):
            _rewrite(conn, pid, keep)
    return {"id": pid, "removed": len(items) - len(keep)}


@router.post("/api/playlists/{pid:int}/order")
def reorder(pid: int, body: Positions, request: Request, user: dict = Depends(require_user)):
    """New order, given as the current positions listed in the order they should play."""
    json_only(request)
    _need(pid, user, edit=True, songs=True)
    with write_tx() as conn:
        items = _items(conn, pid)
        by_pos = {it["position"]: it for it in items}
        if sorted(body.positions) != sorted(by_pos):
            raise HTTPException(409, "The playlist changed meanwhile; reload it and try again.")
        _rewrite(conn, pid, [by_pos[p] for p in body.positions])
    return {"id": pid, "count": len(items)}


@router.get("/api/playlists/{pid:int}.m3u", response_class=PlainTextResponse)
def m3u(pid: int, prefix: str = Query("", max_length=1024), user: dict = Depends(require_user)):
    """Extended M3U of the playlist in order (paths relative to the library, or under ?prefix=)."""
    head = _need(pid, user)
    sep = "\\" if "\\" in prefix else "/"
    base = prefix.rstrip("/\\")
    lines = ["#EXTM3U", f"#PLAYLIST:{head['name']}"]
    for t in _resolved_tracks(pid):
        lines.append(f"#EXTINF:{int(t['length_s'] or 0)},{t['artist']} - {t['title']}")
        rel = t["path"].replace("/", sep) if sep == "\\" else t["path"]
        lines.append(f"{base}{sep}{rel}" if base else rel)
    safe = "".join(c for c in head["name"] if c not in '\\/:*?"<>|').strip() or "playlist"
    name = urllib.parse.quote(f"{safe}.m3u8")
    return PlainTextResponse("\n".join(lines) + "\n", media_type="audio/x-mpegurl; charset=utf-8",
                             headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}"})
