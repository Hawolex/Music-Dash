"""Smart playlists over HTTP: make one, change its rules, fill it now, and try
rules out before saving them. What the rules mean and how a list fills is in
smartrules.py.

  POST /api/playlists/smart/preview   {rules} -> {matches, songs, seconds, sample}
  POST /api/playlists/smart           {name, rules} -> the new list (mine)
  PUT  /api/playlists/{id}/rules      {rules} -> the list, filled again (owner only)
  POST /api/playlists/{id}/refresh    -> the list, filled now (anyone who sees it)
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .auth import require_user
from .db import write_tx
from .guards import Nothing, json_only
from .playlists import _need
from . import smartrules
from .smartrules import Rules

router = APIRouter()


class RulesBody(BaseModel):
    """Body of the preview and of PUT .../rules."""
    rules: Rules


class NewSmart(BaseModel):
    """Body of POST /api/playlists/smart."""
    name: str = Field(min_length=1, max_length=200)
    rules: Rules


@router.post("/api/playlists/smart/preview", dependencies=[Depends(json_only)])
def preview(body: RulesBody, user: dict = Depends(require_user)):
    """What the rules would give for me, without saving anything."""
    return smartrules.preview(body.rules, user["id"])


@router.post("/api/playlists/smart", dependencies=[Depends(json_only)])
def create(body: NewSmart, user: dict = Depends(require_user)):
    """Make a smart playlist of mine and fill it."""
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "Give the playlist a name.")
    with write_tx() as conn:
        pid = conn.execute("INSERT INTO playlists (name, user_id, rules) VALUES (%(n)s, %(uid)s, %(r)s) RETURNING id",
                           {"n": name, "uid": user["id"], "r": body.rules.model_dump_json()}).fetchone()["id"]
        smartrules.fill(conn, pid, body.rules, user["id"])
    return _need(pid, user)


@router.put("/api/playlists/{pid:int}/rules", dependencies=[Depends(json_only)])
def set_rules(pid: int, body: RulesBody, user: dict = Depends(require_user)):
    """Change a smart playlist's rules (owner only) and fill it again."""
    head = _need(pid, user, owner_for="change the rules of")
    if head["rules"] is None:
        raise HTTPException(400, "This is not a smart playlist.")
    with write_tx() as conn:
        conn.execute("UPDATE playlists SET rules = %(r)s WHERE id = %(id)s",
                     {"r": body.rules.model_dump_json(), "id": pid})
        smartrules.fill(conn, pid, body.rules, head["user_id"])
    return _need(pid, user)


@router.post("/api/playlists/{pid:int}/refresh", dependencies=[Depends(json_only)])
def refresh(pid: int, user: dict = Depends(require_user), _body: Nothing | None = None):
    """Fill a smart playlist now (a new draw for a random one)."""
    head = _need(pid, user)
    if head["rules"] is None:
        raise HTTPException(400, "This is not a smart playlist.")
    smartrules.refresh(pid)
    return _need(pid, user)
