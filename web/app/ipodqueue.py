"""The "Add to iPod" queue.

"Add to iPod" anywhere in Music Dash puts songs here; the iPod page copies them
to the device on "Sync now". An entry can be aimed at one iPod (its FireWire
GUID) or at whichever iPod syncs next (guid NULL). The queue lives in the
database rather than the browser so it can be filled on one computer or a
phone and synced from another.

The queue is per user: I see, add to and remove from my own entries only, and
I can aim an entry only at an iPod of mine (devices.require_owned).

  GET  /api/ipod/queue          {items: [{path, title, artist, device, added_at}]}
  POST /api/ipod/queue          {items: [{path, title?, artist?, device?}]} -> {added}
  POST /api/ipod/queue/remove   {paths?, device?, any?, all?} -> {removed}

Remove picks entries by path (`paths`, or every path with `all`) and by iPod:
no `device` key = for every iPod; `device: null` = the ones for any iPod;
`device: GUID` = the ones for that iPod, plus the "any iPod" ones when `any`
is true (after a sync, both kinds went onto that iPod).
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .auth import require_user
from .db import fetch_all, write_tx
from .devices import normal_guid, require_owned
from .guards import json_only

router = APIRouter()

MAX_ITEMS = 5000       # per request
MAX_PATHS = 20000


class Item(BaseModel):
    """One song to queue; `device` is the GUID of one of my iPods, or null for any."""
    path: str = Field(min_length=1, max_length=4000)
    title: str = Field(default="", max_length=500)
    artist: str = Field(default="", max_length=500)
    device: str | None = None


class AddBody(BaseModel):
    """Body of POST /api/ipod/queue."""
    items: list[Item] = Field(max_length=MAX_ITEMS)


class RemoveBody(BaseModel):
    """Body of POST /api/ipod/queue/remove (see the module docstring)."""
    paths: list[str] | None = Field(default=None, max_length=MAX_PATHS)
    device: str | None = None     # only meaningful when sent
    any: bool = False
    all: bool = False


@router.get("/api/ipod/queue")
def list_queue(user: dict = Depends(require_user)):
    """My queued songs, oldest first."""
    rows = fetch_all(
        """SELECT q.path, q.title, q.artist, q.guid AS device, q.added_at
           FROM ipod_queue q WHERE q.user_id = %(uid)s ORDER BY q.added_at, q.id""", {"uid": user["id"]})
    return {"items": rows}


@router.post("/api/ipod/queue")
def add(body: AddBody, request: Request, user: dict = Depends(require_user)):
    """Queue songs for me; ones already waiting for the same iPod are skipped."""
    json_only(request)
    # Each iPod is checked once, however many songs are aimed at it.
    guids = {text: require_owned(text, user) for text in {it.device for it in body.items if it.device}}
    added = 0
    with write_tx() as conn:
        for it in body.items:
            added += conn.execute(
                """INSERT INTO ipod_queue (guid, path, title, artist, user_id)
                   VALUES (%(g)s, %(p)s, %(t)s, %(a)s, %(u)s)
                   ON CONFLICT (user_id, coalesce(guid, ''), path) DO NOTHING""",
                {"g": guids.get(it.device), "p": it.path, "t": it.title, "a": it.artist, "u": user["id"]}).rowcount
    return {"added": added}


@router.post("/api/ipod/queue/remove")
def remove(body: RemoveBody, request: Request, user: dict = Depends(require_user)):
    """Remove entries of mine, picked by path and/or iPod (see the module docstring)."""
    json_only(request)
    if not body.all and not body.paths:
        raise HTTPException(400, "Say which paths to remove, or all.")
    where, params = ["user_id = %(uid)s"], {"uid": user["id"]}
    if not body.all:
        where.append("path = ANY(%(paths)s)")
        params["paths"] = body.paths
    if "device" in body.model_fields_set:
        if body.device is None:
            where.append("guid IS NULL")
        else:
            params["g"] = normal_guid(body.device)
            where.append("(guid = %(g)s OR guid IS NULL)" if body.any else "guid = %(g)s")
    with write_tx() as conn:
        removed = conn.execute("DELETE FROM ipod_queue WHERE " + " AND ".join(where), params).rowcount
    return {"removed": removed}
