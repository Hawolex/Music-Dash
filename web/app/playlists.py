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

Every playlist belongs to the logged-in user who made it: the list shows only
mine, and another user's id is a 404 here. Writes go through one READ WRITE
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
from .sqlparts import TRACK_COLUMNS
from .guards import Nothing, json_only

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


# The iPods a playlist is aimed at (GUIDs); empty = every iPod.
DEVICES_SUB = "(SELECT coalesce(array_agg(d.guid ORDER BY d.guid), '{}'::text[]) FROM playlist_devices d WHERE d.playlist_id = p.id)"


def _need(pid: int, user: dict) -> dict:
    """The user's playlist header, or 404 (also for somebody else's playlist)."""
    row = fetch_one(f"""SELECT p.id, p.name, p.ipod, p.user_id, p.created_at, p.updated_at, {DEVICES_SUB} AS devices
                        FROM playlists p WHERE p.id = %(id)s AND p.user_id = %(uid)s""",
                    {"id": pid, "uid": user["id"]})
    if not row:
        raise HTTPException(404, "Playlist not found")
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


@router.get("/api/playlists")
def playlists(user: dict = Depends(require_user)):
    """My playlists with song count (available / stored) and total length, by name."""
    rows = fetch_all(
        f"""SELECT p.id, p.name, p.ipod, p.user_id, p.created_at, p.updated_at, {DEVICES_SUB} AS devices,
                   count(r.position) AS items, count(t.path) AS tracks,
                   coalesce(sum(t.length_s), 0) AS seconds, coalesce(sum(t.size_bytes), 0) AS bytes
            FROM playlists p
            LEFT JOIN ({RESOLVED_ITEMS}) r ON r.playlist_id = p.id
            LEFT JOIN tracks t ON t.path = r.path
            WHERE p.user_id = %(uid)s
            GROUP BY p.id
            ORDER BY lower(p.name), p.id""", {"uid": user["id"]})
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
    return {**row, "devices": [], "items": 0, "tracks": 0, "seconds": 0, "bytes": 0}


@router.patch("/api/playlists/{pid:int}")
def update(pid: int, body: PlaylistPatch, request: Request, user: dict = Depends(require_user)):
    """Rename a playlist, switch iPod sync on or off, and/or say which of my iPods it goes to."""
    json_only(request)
    _need(pid, user)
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
    if body.ipod is not None:
        sets.append("ipod = %(i)s")
        params["i"] = body.ipod
    if sets or devices is not None:
        with write_tx() as conn:
            if sets:
                conn.execute(f"UPDATE playlists SET {', '.join(sets)}, updated_at = now() WHERE id = %(id)s", params)
            if devices is not None:
                conn.execute("DELETE FROM playlist_devices WHERE playlist_id = %(id)s", {"id": pid})
                for g in devices:
                    # Only an iPod of mine (an admin: any known iPod); see devices.require_owned.
                    if not conn.execute(
                            "SELECT 1 FROM ipod_devices WHERE guid = %(g)s AND (user_id = %(uid)s OR %(admin)s)",
                            {"g": g, "uid": user["id"], "admin": bool(user.get("is_admin"))}).fetchone():
                        raise HTTPException(404, f"No iPod with GUID {g} is known here.")
                    conn.execute("INSERT INTO playlist_devices (playlist_id, guid) VALUES (%(id)s, %(g)s)", {"id": pid, "g": g})
                conn.execute("UPDATE playlists SET updated_at = now() WHERE id = %(id)s", {"id": pid})
    return _need(pid, user)


@router.delete("/api/playlists/{pid:int}")
def delete(pid: int, request: Request, user: dict = Depends(require_user), _body: Nothing | None = None):
    """Delete a playlist and its items."""
    json_only(request)
    _need(pid, user)
    with write_tx() as conn:
        conn.execute("DELETE FROM playlists WHERE id = %(id)s", {"id": pid})
    return {"id": pid, "deleted": True}


# --------------------------------------------------------------------------- one list

@router.get("/api/playlists/{pid:int}")
def playlist(pid: int, user: dict = Depends(require_user)):
    """One playlist: its tracks in order (TRACK_COLUMNS + position) and items whose song is gone."""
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
    _need(pid, user)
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
    _need(pid, user)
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
    _need(pid, user)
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
