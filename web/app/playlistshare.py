"""Sharing playlists with other people on this server.

Two ways, chosen by the one who shares:

- **Together:** the people picked are added to the list (playlist_members). They
  see it among their own playlists and in their music apps, and may add, remove
  and reorder songs; each picks their own iPods for it. Only the owner renames,
  shares or deletes it. Anyone in it may leave; the owner may take anyone out.
- **A copy:** each person picked gets a new playlist of their own with the same
  name and songs, separate from then on.

  GET    /api/playlists/people              the other users [{id, name}], to pick from
  POST   /api/playlists/{id}/members        {user_ids} -> {members}   (owner only)
  DELETE /api/playlists/{id}/members/{uid}  the owner takes uid out; uid = me: leave
  POST   /api/playlists/{id}/copy           {user_ids} -> {copies}    (anyone in the list)

Users do not see each other anywhere else; picking someone needs their name and
nothing more, so /people gives only id and name.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .auth import require_user
from .db import fetch_all, write_tx
from .guards import Nothing, json_only
from .playlists import _need

router = APIRouter()


class People(BaseModel):
    """Body of the share and copy calls: the users picked."""
    user_ids: list[int] = Field(min_length=1, max_length=200)


def _known(ids: list[int], me: int) -> list[int]:
    """The ids that are users other than me, in the order given (each once); 404 for an unknown one."""
    want = [i for i in dict.fromkeys(ids) if i != me]
    found = {r["id"] for r in fetch_all("SELECT id FROM users WHERE id = ANY(%(ids)s)", {"ids": want})}
    if len(found) != len(want):
        raise HTTPException(404, "No such user.")
    return want


@router.get("/api/playlists/people")
def people(user: dict = Depends(require_user)):
    """Everyone else on this server, by name: whom a playlist can be shared with."""
    rows = fetch_all("SELECT id, name FROM users WHERE id <> %(me)s ORDER BY lower(name), id", {"me": user["id"]})
    return {"people": rows}


@router.post("/api/playlists/{pid:int}/members", dependencies=[Depends(json_only)])
def share(pid: int, body: People, user: dict = Depends(require_user)):
    """Share the list to work on together with the people picked (owner only); already in: no change."""
    _need(pid, user, owner_for="share")
    ids = _known(body.user_ids, user["id"])
    with write_tx() as conn:
        for uid in ids:
            conn.execute("""INSERT INTO playlist_members (playlist_id, user_id) VALUES (%(p)s, %(u)s)
                            ON CONFLICT DO NOTHING""", {"p": pid, "u": uid})
    return {"members": _need(pid, user)["members"]}


@router.delete("/api/playlists/{pid:int}/members/{uid:int}", dependencies=[Depends(json_only)])
def unshare(pid: int, uid: int, user: dict = Depends(require_user), _body: Nothing | None = None):
    """Take someone out of a shared list: the owner may take anyone out, anyone else only themselves (leave)."""
    head = _need(pid, user)
    if uid != user["id"] and not head["mine"]:
        raise HTTPException(403, f"Only {head['owner']}, who made this playlist, can take others out of it.")
    with write_tx() as conn:
        gone = conn.execute("DELETE FROM playlist_members WHERE playlist_id = %(p)s AND user_id = %(u)s",
                            {"p": pid, "u": uid}).rowcount
    if not gone:
        raise HTTPException(404, "Not in this playlist.")
    return {"members": _need(pid, user)["members"] if uid != user["id"] else [], "left": uid == user["id"]}


@router.post("/api/playlists/{pid:int}/copy", dependencies=[Depends(json_only)])
def copy(pid: int, body: People, user: dict = Depends(require_user)):
    """Give each person picked a playlist of their own with this list's name and songs."""
    head = _need(pid, user)
    ids = list(dict.fromkeys(body.user_ids))
    others = _known([i for i in ids if i != user["id"]], user["id"])
    targets = others + ([user["id"]] if user["id"] in ids else [])   # a copy for myself too, when asked
    with write_tx() as conn:
        for uid in targets:
            new = conn.execute("INSERT INTO playlists (name, user_id) VALUES (%(n)s, %(u)s) RETURNING id",
                               {"n": head["name"], "u": uid}).fetchone()["id"]
            conn.execute("""INSERT INTO playlist_items (playlist_id, position, ref, norm_artist, norm_title, added_at)
                            SELECT %(new)s, position, ref, norm_artist, norm_title, added_at
                            FROM playlist_items WHERE playlist_id = %(p)s""", {"new": new, "p": pid})
    return {"copies": len(targets)}
